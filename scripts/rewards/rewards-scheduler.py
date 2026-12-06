#!/usr/bin/env python3
"""Event-driven Microsoft Rewards scheduler.

Replaces the old polling design (cron every 10 min + monitor-task.sh
polling /status every 15 s) with a single long-running daemon that:

  * subscribes to the Control API SSE stream (/events) and reacts to
    'exit' / 'status' events instead of polling,
  * starts a new run at the next anchored start: 06:00 America/Los_Angeles
    (22:00 SGT in winter) plus a random 0-60 min jitter, so the whole run
    stays inside one Microsoft day (reset 16:00 SGT) and inside US daytime,
  * records success, picks the next anchored start, and releases the
    keepalive Worker exactly once per finished run.

State files (same as the old scripts, so a rollback keeps working):
  /data/home/.last_success_ts      epoch seconds of last successful run
  /data/home/.next_interval_sec    seconds until the next anchored start
  /data/home/.last_processed_run_id  runId already handled

Logs: /data/home/rewards-scheduler.log (rotated at 5 MB, 1 backup).
Only event-driven wakeups are logged; there is no periodic polling.
A separate watchdog timer (rewards-watchdog) restarts this service if
it dies, and only it may start a run when nothing has succeeded for
36 h. That is the fallback, not the scheduler.
"""
import fcntl
import json
import logging
import logging.handlers
import os
import random
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
except ImportError:  # very old Python; Box has 3.13 so this never fires
    ZoneInfo = None
import urllib.error
import urllib.request
from queue import Empty, Queue

HOME = os.environ.get("DAILY_AUTO_HOME", "/data/home")
REWARDS_DIR = os.path.join(HOME, "Microsoft-Rewards-Script")
DASHBOARD_DIR = os.path.join(HOME, "rewards-dashboard", "rewards-dashboard")
API_URL = "http://127.0.0.1:3010"
WORKER_URL = os.environ.get("KEEPALIVE_WORKER_URL", "https://YOUR-KEEPALIVE-WORKER.example.workers.dev")
NODE_BIN = os.environ.get("NODE_BIN", "node")  # Node.js binary used to start the bot API/dashboard
UA = {"User-Agent": "curl/8.0"}
LOG_FILE = os.path.join(HOME, "rewards-scheduler.log")
LOCK_FILE = "/tmp/rewards-scheduler.lock"
LAST_RUN_FILE = os.path.join(HOME, ".last_success_ts")
NEXT_INTERVAL_FILE = os.path.join(HOME, ".next_interval_sec")
PROCESSED_FILE = os.path.join(HOME, ".last_processed_run_id")
ANCHOR_TZ = "America/Los_Angeles"  # Rewards account is US; reset is midnight Pacific
ANCHOR_HOUR = 6                    # start at 06:00 US Pacific
ANCHOR_JITTER_MAX = 3600           # random 0-60 min after the anchor
INTERVAL_MIN = 60                  # sanity bounds for the stored interval
INTERVAL_MAX = 48 * 3600
LONG_RUN_ALERT_AFTER = 12 * 3600
LONG_RUN_CHECK_EVERY = 15 * 60  # wake at most every 15 min to check run age
LEASE_RENEW_EVERY = 5 * 3600  # re-POST /start before the Worker 6h cap hits

log = logging.getLogger("rewards-scheduler")
handler = logging.handlers.RotatingFileHandler(
    LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=1, encoding="utf-8"
)
handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
log.addHandler(handler)
log.setLevel(logging.INFO)


def load_env():
    env = {}
    try:
        with open(os.path.join(REWARDS_DIR, ".env"), encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return env


ENV = load_env()
API_TOKEN = ENV.get("API_TOKEN", "")
WORKER_TOKEN = ENV.get("WORKER_TOKEN", "")


def api_request(method, path, body=None, timeout=15):
    req = urllib.request.Request(
        API_URL + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **UA,
                 **({"Authorization": "Bearer " + API_TOKEN} if API_TOKEN else {})},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
        return resp.status, json.loads(raw) if raw else {}


def api_get(path, timeout=15):
    try:
        return api_request("GET", path, timeout=timeout)[1]
    except Exception as e:  # noqa: BLE001 - reconnect / retry path
        log.warning("API GET %s failed: %s", path, e)
        return None


def worker_post(endpoint, data=None):
    if not WORKER_TOKEN:
        log.warning("WORKER_TOKEN not set, cannot %s worker", endpoint)
        return False
    try:
        req = urllib.request.Request(
            WORKER_URL + "/" + endpoint, method="POST",
            data=json.dumps(data).encode() if data is not None else b"",
            headers={"Content-Type": "application/json", **UA,
                     "Authorization": "Bearer " + WORKER_TOKEN},
        )
        with urllib.request.urlopen(req, timeout=10):
            return True
    except Exception as e:  # noqa: BLE001
        log.warning("worker %s failed: %s", endpoint, e)
        return False


def worker_log(level, message):
    if not WORKER_TOKEN:
        return
    try:
        req = urllib.request.Request(
            WORKER_URL + "/log", method="POST",
            data=json.dumps({"level": level, "source": "LOCAL", "message": message}).encode(),
            headers={"Content-Type": "application/json", **UA,
                     "Authorization": "Bearer " + WORKER_TOKEN},
        )
        with urllib.request.urlopen(req, timeout=5):
            pass
    except Exception:  # noqa: BLE001 - best effort only
        pass


def read_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def write_file_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    os.replace(tmp, path)


def is_success(exit_json):
    if not isinstance(exit_json, dict):
        return False
    return (
        exit_json.get("executionComplete") is True
        and exit_json.get("signal") is None
        and not exit_json.get("error")
        and (
            (exit_json.get("status") == "completed" and exit_json.get("code") == 0)
            or (exit_json.get("status") == "partial" and exit_json.get("code") in (0, 1))
        )
    )


def _fmt_sgt(epoch):
    """Format an epoch as Singapore wall time (UTC+8, no DST)."""
    return time.strftime("%Y-%m-%d %H:%M SGT", time.gmtime(epoch + 8 * 3600))


def next_anchor_epoch(now=None, jitter=None):
    """Epoch of the next anchored start: 06:00 America/Los_Angeles plus a
    random 0-60 min jitter (jitter=None rolls a fresh one; pass 0 for a
    deterministic value). Falls back to 22:00 SGT (14:00 UTC) if the tz
    database is unavailable."""
    now = time.time() if now is None else now
    if jitter is None:
        jitter = random.randint(0, ANCHOR_JITTER_MAX)
    if ZoneInfo is not None:
        try:
            tz = ZoneInfo(ANCHOR_TZ)
            local_now = datetime.fromtimestamp(now, tz)
            target = local_now.replace(hour=ANCHOR_HOUR, minute=0, second=0, microsecond=0)
            if target.timestamp() <= now:
                target = target + timedelta(days=1)
            return int(target.timestamp()) + jitter
        except Exception:  # noqa: BLE001 - fall through to the SGT fallback
            pass
    utc_now = datetime.fromtimestamp(now, timezone.utc)
    target = utc_now.replace(hour=14, minute=0, second=0, microsecond=0)
    if target.timestamp() <= now:
        target = target + timedelta(days=1)
    return int(target.timestamp()) + jitter


def handle_exit(exit_json):
    """Handle one finished run. Returns next interval in seconds, or None."""
    if not isinstance(exit_json, dict):
        return None
    run_id = exit_json.get("runId")
    if not run_id:
        return None
    if read_file(PROCESSED_FILE) == run_id:
        return None
    write_file_atomic(PROCESSED_FILE, run_id)
    status = exit_json.get("status")
    code = exit_json.get("code")
    log.info("run finished: %s status=%s code=%s", run_id, status, code)
    if is_success(exit_json):
        now = int(time.time())
        target = next_anchor_epoch(now)
        next_sec = target - now
        write_file_atomic(LAST_RUN_FILE, str(now))
        write_file_atomic(NEXT_INTERVAL_FILE, str(next_sec))
        worker_post("release", {"nextIntervalSec": next_sec})
        log.info("run succeeded, next run at %s (in %.2f h)", _fmt_sgt(target), next_sec / 3600)
        return next_sec
    worker_post("release")
    log.info("run did not succeed (%s), keeping last success time", status)
    return None

def check_lease_renew(current_run, run_start_ts, last_renew_ts):
    """Re-acquire the keepalive lease every 5 h while a run is active.

    The Worker stops renewing 6 h after /start, which would let the box
    pause mid-run. Re-POSTing /start resets its clock, so in effect the
    6 h cap is gone: the lease lasts as long as the run does (the box
    itself still stops after 8 h continuous on the free plan, and the
    Worker wakes it again after that).
    Returns the updated last_renew_ts.
    """
    if not current_run or not run_start_ts:
        return last_renew_ts
    now = time.time()
    base = last_renew_ts or run_start_ts
    if now - base >= LEASE_RENEW_EVERY:
        if worker_post("start"):
            log.info("lease renewed for run %s (%.1f h in)", current_run, (now - run_start_ts) / 3600)
            return now
    return last_renew_ts


def cooldown_until():
    """Epoch of the next scheduled start. A stale/corrupt interval falls
    back to the next anchored start (deterministic, no jitter)."""
    last = read_file(LAST_RUN_FILE)
    nxt = read_file(NEXT_INTERVAL_FILE)
    try:
        last_ts = int(last)
        interval = int(nxt)
    except ValueError:
        return next_anchor_epoch(jitter=0)
    if not (INTERVAL_MIN <= interval <= INTERVAL_MAX):
        return next_anchor_epoch(jitter=0)
    return last_ts + interval

def run_started_epoch(st):
    """Parse Control API startedAt (ISO, Z) to epoch, or None."""
    if not isinstance(st, dict):
        return None
    raw = st.get("startedAt") or (st.get("run") or {}).get("startedAt")
    if not raw:
        return None
    try:
        from datetime import datetime, timezone
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def check_long_run(current_run, run_start_ts, alerted_run):
    """If the active run is over 12 h, push ONE alert to the Worker log.

    The Worker log is what an external monitor polls (no SSH into the
    box), so this is the push side of the alert: the monitor sees the
    ERROR line and notifies you. Returns the alerted runId (or unchanged).
    """
    if not current_run or not run_start_ts or alerted_run == current_run:
        return alerted_run
    elapsed = time.time() - run_start_ts
    if elapsed < LONG_RUN_ALERT_AFTER:
        return alerted_run
    msg = ("ALERT long run: Rewards run %s running %.1f h, no exit yet"
           % (current_run, elapsed / 3600))
    worker_log("ERROR", msg)
    log.warning("%s", msg)
    return current_run


def ensure_api_and_dashboard():
    if api_get("/status") is None:
        log.info("Control API down, starting it")
        subprocess.Popen(
            [NODE_BIN, "dist/control-api/server.js"],
            cwd=REWARDS_DIR, env={**os.environ, "API_MODE": "true"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        time.sleep(3)
    try:
        urllib.request.urlopen("http://127.0.0.1:8890", timeout=5)
    except urllib.error.HTTPError:
        pass  # any HTTP response (e.g. 401 auth) means it is up
    except Exception:  # noqa: BLE001
        log.info("Dashboard down, starting it")
        subprocess.Popen(
            [NODE_BIN, "--env-file-if-exists=.env", "server.js"],
            cwd=DASHBOARD_DIR,
            env={**os.environ, "PORT": "8890", "CONTROL_API_URL": API_URL},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        time.sleep(2)


def start_run():
    worker_post("start")
    worker_log("INFO", "preparing to start a new Rewards run")
    try:
        status_code, resp = api_request("POST", "/start", {}, timeout=20)
    except Exception as e:  # noqa: BLE001
        log.warning("start failed: %s", e)
        worker_post("release")
        return None
    if status_code not in (200, 202, 409):
        log.warning("start failed, HTTP=%s", status_code)
        worker_post("release")
        return None
    run_id = resp.get("runId")
    if not run_id:
        st = api_get("/status")
        run_id = st.get("runId") if st else None
    if run_id:
        log.info("run started: %s", run_id)
    return run_id


def sse_thread(events):
    """Connect to /events, push (event, data) into the queue, reconnect on drop."""
    backoff = 5
    while True:
        try:
            req = urllib.request.Request(
                API_URL + "/events?replay=0",
                headers={**UA, **({"Authorization": "Bearer " + API_TOKEN} if API_TOKEN else {})},
            )
            with urllib.request.urlopen(req, timeout=35) as resp:
                backoff = 5
                event = None
                data_lines = []
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        if event and data_lines:
                            try:
                                events.put((event, json.loads("".join(data_lines))))
                            except json.JSONDecodeError:
                                pass
                        event, data_lines = None, []
                        continue
                    if line.startswith(":"):
                        continue
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].strip())
        except Exception as e:  # noqa: BLE001
            log.warning("SSE disconnected (%s), reconnecting in %ss", e, backoff)
        events.put(("disconnected", None))
        time.sleep(backoff)
        backoff = min(backoff * 2, 30)


def main():
    lock_fd = os.open(LOCK_FILE, os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another scheduler is running, exiting")
        return 0
    log.info("event-driven scheduler starting")
    ensure_api_and_dashboard()

    events = Queue()
    threading.Thread(target=sse_thread, args=(events,), daemon=True).start()

    current_run = None
    run_start_ts = None
    alerted_run = None
    last_renew_ts = None
    # One reconciliation at startup: a run may already be active, or a
    # finished run may be waiting to be handled.
    st = api_get("/status")
    if st:
        if st.get("state") in ("starting", "running", "stopping"):
            current_run = st.get("runId")
            run_start_ts = run_started_epoch(st) or time.time()
            last_renew_ts = time.time()
            log.info("attaching to active run: %s", current_run)
            # A run we attach to may not have acquired the keepalive
            # lease (e.g. it was started by hand / restart). Acquire it
            # now, otherwise the box can auto-pause after 30 min idle
            # while the run is still going.
            worker_post("start")
        elif st.get("lastExit"):
            handle_exit(st["lastExit"])

    _until = cooldown_until()
    if _until is not None:
        log.info("next run scheduled at %s", _fmt_sgt(_until))

    while True:
        until = cooldown_until()
        timeout = LONG_RUN_CHECK_EVERY
        if current_run is None and until is not None:
            timeout = min(max(0, until - time.time()), LONG_RUN_CHECK_EVERY)
        try:
            event, data = events.get(timeout=timeout)
        except Empty:
            if current_run is None:
                # Cooldown elapsed, no run active: start one.
                if until is not None and time.time() >= until:
                    current_run = start_run()
                    if current_run:
                        run_start_ts = time.time()
                        last_renew_ts = time.time()
                continue
            alerted_run = check_long_run(current_run, run_start_ts, alerted_run)
            last_renew_ts = check_lease_renew(current_run, run_start_ts, last_renew_ts)
            continue

        if event == "disconnected":
            # Reconnecting in the SSE thread; reconcile once, no polling.
            st = api_get("/status")
            if st:
                if st.get("state") in ("starting", "running", "stopping"):
                    current_run = st.get("runId")
                elif st.get("lastExit"):
                    handle_exit(st["lastExit"])
                    current_run = None
                    run_start_ts = None
            continue
        if event == "hello":
            if isinstance(data, dict):
                if data.get("state") in ("starting", "running", "stopping"):
                    if data.get("runId") != current_run:
                        current_run = data.get("runId")
                        run_start_ts = run_started_epoch(data) or time.time()
                elif data.get("lastExit"):
                    handle_exit(data["lastExit"])
                    current_run = None
                    run_start_ts = None
            continue
        if event == "status":
            if isinstance(data, dict):
                if data.get("state") in ("starting", "running", "stopping"):
                    if data.get("runId") != current_run:
                        current_run = data.get("runId")
                        run_start_ts = run_started_epoch(data) or time.time()
                elif data.get("reason") == "exit" and data.get("lastExit"):
                    handle_exit(data["lastExit"])
                    current_run = None
                    run_start_ts = None
            continue
        if event == "exit":
            handle_exit(data)
            current_run = None
            run_start_ts = None
            continue
        # 'log' events and anything else: ignore, no polling, no logging.


if __name__ == "__main__":
    sys.exit(main())
