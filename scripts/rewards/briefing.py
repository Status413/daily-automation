#!/usr/bin/env python3
"""Daily briefing for the Microsoft Rewards auto-run + sign-in check-ins.

Reads the Rewards dashboard SQLite (read-only), the scheduler log, the
systemd service state and the yhlol / V2EX / zodgame check-in logs, all
local on this Box, and prints a concise Chinese summary. Run by Muse's
20:00 SGT cron via SSH; the cron relays this output to you. It also
writes the same numbers as JSON to public/stats.json, which the daily
dashboard page (Muse artifact) fetches to render. Exits non-zero on
failure so a broken check is loud instead of silent.

Times: the Box clock is UTC; display times in Asia/Singapore (UTC+8).
The Rewards run is anchored at 06:00 America/Los_Angeles, so in SGT it
starts ~22:00 the previous evening and finishes ~06:00 the same morning.
The 20:00 briefing therefore reports the run that started last night.
"""

import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SGT = ZoneInfo("Asia/Singapore")
HOME = Path(os.environ.get("DAILY_AUTO_HOME", "/data/home"))
DB = HOME / "rewards-dashboard/rewards-dashboard/data/dashboard.sqlite"
SCHED_LOG = HOME / "rewards-scheduler.log"
YHLOL_LOG = HOME / "scripts/yhlol/checkin.log"
V2EX_LOG = HOME / "scripts/v2ex/claim.log"
ZODGAME_LOG = HOME / "scripts/zodgame/signin.log"
STATS_JSON = HOME / "scripts/rewards/public/stats.json"
HISTORY_JSON = HOME / "daily-dashboard-public/history.json"
# Public display label per Rewards account (never an email). Add a new
# account here when one is added; the DB still keys accounts by email.
ACCOUNT_LABELS = {
    "you@example.com": "主账号",  # 换成你自己的 Rewards 账号邮箱（仅作内部标识，不会公开）
}


def to_sgt(iso: str) -> datetime:
    """Parse an ISO timestamp (UTC, may carry nanosecond precision) to SGT."""
    s = iso.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})\.(\d+)(.*)$", s)
    if m:
        s = m.group(1) + "." + m.group(2)[:6] + m.group(3)
    return datetime.fromisoformat(s).astimezone(SGT)


def fmt_dt(dt: datetime) -> str:
    return dt.strftime("%m-%d %H:%M")


def fmt_dur(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    return f"{h}小时{m}分" if h else f"{m}分钟"


def check_log_today(path: Path, today: str, ok_words: tuple[str, ...]) -> tuple[bool, str, str]:
    """Return (ok, detail_line, error_line) for today's entries in a log."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return False, "", "log missing"
    ok_line = ""
    err_line = ""
    for line in text.splitlines():
        if today not in line:
            continue
        if any(w in line for w in ok_words):
            ok_line = line.strip()
        if "ERROR" in line:
            err_line = line.strip()
    return bool(ok_line), ok_line, err_line


def _after_arrow(detail: str, word: str):
    """Number after 'word N -> M' in a log line, else the plain 'word N'."""
    m = re.search(rf"{word}\s*\d+\s*->\s*(\d+)", detail or "")
    if m:
        return int(m.group(1))
    m = re.search(rf"{word}\s*(\d+)", detail or "")
    return int(m.group(1)) if m else None


def update_history(data: dict, today: str) -> None:
    """Upsert today's snapshot into the public history file (by date).

    The public static dashboard reads this for the per-item history
    pages. One entry per date; re-running the same day overwrites it.
    """
    rew = data.get("rewards", {})
    ci = data.get("checkins", {})
    y = ci.get("yhlol", {})
    v = ci.get("v2ex", {})
    z = ci.get("zodgame", {})
    entry = {
        "date": today,
        "rewards": {
            "gained": rew.get("gained", 0),
            "balance": rew.get("balance"),
            "outcome": rew.get("outcome"),
        },
        "accounts": [
            {"label": a.get("label"), "gained": a.get("gained"),
             "balance": a.get("balance"), "outcome": a.get("outcome")}
            for a in data.get("accounts", [])
        ],
        "yhlol": {"ok": y.get("ok", False), "points": y.get("points"),
                  "xp": y.get("xp"), "level": y.get("level")},
        "v2ex": {"ok": v.get("ok", False),
                 "streak": _after_arrow(v.get("detail", ""), "streak")},
        "zodgame": {"ok": z.get("ok", False),
                    "total_days": _after_arrow(z.get("detail", ""), "total")},
    }
    HISTORY_JSON.parent.mkdir(parents=True, exist_ok=True)
    if HISTORY_JSON.exists():
        hist = json.loads(HISTORY_JSON.read_text(encoding="utf-8"))
    else:
        hist = {"updated_at_sgt": None, "history": []}
    rows = [r for r in hist.get("history", []) if r.get("date") != today]
    rows.append(entry)
    rows.sort(key=lambda r: r.get("date", ""))
    hist["history"] = rows
    hist["updated_at_sgt"] = datetime.now(timezone.utc).astimezone(SGT).strftime("%Y-%m-%d %H:%M:%S")
    HISTORY_JSON.write_text(
        json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def main() -> int:
    now_sgt = datetime.now(timezone.utc).astimezone(SGT)
    today = now_sgt.strftime("%Y-%m-%d")
    lines: list[str] = []
    problems: list[str] = []
    data: dict = {
        "generated_at_sgt": now_sgt.strftime("%Y-%m-%d %H:%M:%S"),
        "date": today,
        "rewards": {},
        "accounts": [],
        "scheduler": {},
        "checkins": {},
        "problems": [],
    }

    # ---- Rewards: latest run + accounts (dashboard DB, read-only) ----
    try:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        cur = con.cursor()
        run = cur.execute(
            "SELECT status, start_ts, end_ts, total_gained, old_total,"
            " new_total, runtime_min, exit_code, outcome FROM runs"
            " ORDER BY start_ts DESC LIMIT 1"
        ).fetchone()
        accounts = cur.execute(
            "SELECT email, status, last_start_at, last_end_at, last_gained,"
            " last_points, last_duration_sec, last_outcome, last_error"
            " FROM accounts"
        ).fetchall()
        con.close()
    except Exception as e:  # noqa: BLE001 - report, don't crash silently
        print(f"简报失败：读不到 dashboard 数据库：{e}")
        return 1

    if run:
        status, start_ts, end_ts, gained, old_total, new_total, runtime_min, code, outcome = run
        start = to_sgt(start_ts)
        end = to_sgt(end_ts) if end_ts else None
        dur = fmt_dur(runtime_min * 60) if runtime_min else "未知"
        data["rewards"] = {
            "start": start.strftime("%Y-%m-%d %H:%M"),
            "end": end.strftime("%Y-%m-%d %H:%M") if end else None,
            "duration": dur,
            "gained": gained or 0,
            "balance_before": old_total,
            "balance": new_total,
            "outcome": outcome or status,
            "exit_code": code,
            "running": end is None,
        }
        if end:
            lines.append(
                f"Rewards 今日跑批：{fmt_dt(start)}–{fmt_dt(end)}（{dur}），"
                f"+{gained or 0} 分，余额 {old_total}→{new_total}，"
                f"结果 {outcome or status}（exit {code}）。"
            )
        else:
            lines.append(
                f"Rewards 跑批进行中：{fmt_dt(start)} 开始，已跑 {dur}，"
                f"还没结束。"
            )
            problems.append("跑批在 20:00 仍未结束")
    else:
        lines.append("Rewards：数据库里还没有跑批记录。")
        problems.append("数据库里没有跑批记录")

    for i, acc in enumerate(accounts):
        email, astatus, _ls, _le, lg, lp, ldur, lout, lerr = acc
        # Public stats.json identifies accounts by a neutral label only;
        # the email stays the internal DB key and in the private briefing.
        label = ACCOUNT_LABELS.get(email) or f"账号{i + 1}"
        data["accounts"].append({
            "label": label, "balance": lp, "gained": lg,
            "outcome": lout, "unobtained": lerr or "",
        })
        if lerr:
            lines.append(f"账号 {email}：余额 {lp}，上次 {lout}，+{lg} 分。")
            lines.append(f"  未拿到：{lerr}")
        else:
            lines.append(f"账号 {email}：余额 {lp}，上次 {lout}，+{lg} 分。")

    # ---- Scheduler log: next run + any recent ERROR ----
    next_run = None
    run_active = False
    errors: list[str] = []
    try:
        log_text = SCHED_LOG.read_text(encoding="utf-8", errors="replace")
        for line in log_text.splitlines():
            if "run started:" in line:
                run_active = True
            if "run finished:" in line:
                run_active = False
            if "next run at" in line or "next run scheduled at" in line:
                m = re.search(r"next run (?:scheduled )?at (.+?)(?: \(|$)", line)
                if m:
                    next_run = m.group(1).strip()
            if "ERROR" in line or "ALERT long run" in line:
                errors.append(line.strip())
    except FileNotFoundError:
        problems.append("找不到 scheduler 日志")

    data["scheduler"] = {"next_run": next_run, "run_active": run_active}
    if next_run:
        lines.append(f"下次跑批：{next_run}。")
    if run_active:
        lines.append("调度器显示当前有跑批在进行。")
    for e in errors[-3:]:
        lines.append(f"调度器错误：{e}")

    # ---- Scheduler service state ----
    try:
        svc = subprocess.run(
            ["systemctl", "--user", "is-active", "rewards-scheduler.service"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        svc = "unknown"
    data["scheduler"]["service"] = svc
    lines.append(f"调度器服务：{svc}。")
    if svc not in ("active",):
        problems.append(f"调度器服务状态异常：{svc}")

    # ---- Daily check-ins: yhlol / V2EX / zodgame ----
    checks = {
        "yhlol": (YHLOL_LOG, ("already checked in", "signed in"), "云尾图书馆"),
        "v2ex": (V2EX_LOG, ("claimed", "already claimed"), "V2EX"),
        "zodgame": (ZODGAME_LOG, ("signed in", "already signed in", "今天已签到"), "zodgame"),
    }
    for key, (path, ok_words, label) in checks.items():
        ok, detail, err = check_log_today(path, today, ok_words)
        entry: dict = {"ok": ok, "detail": detail}
        if err == "log missing":
            entry["error"] = "log missing"
            problems.append(f"{label}：找不到签到日志")
            lines.append(f"{label}：找不到签到日志。")
        elif err:
            entry["error"] = err
            problems.append(f"{label} 今日出错：{err}")
            lines.append(f"{label} 今日出错：{err}")
        elif ok:
            m = re.search(r"(\d+) points, (\d+) xp, Lv\.(\d+)", detail)
            if m and key == "yhlol":
                entry.update({"points": int(m.group(1)), "xp": int(m.group(2)), "level": int(m.group(3))})
                lines.append(f"{label}：今日已签到，{m.group(1)} 积分，{m.group(2)} XP，Lv.{m.group(3)}。")
            else:
                lines.append(f"{label}：今日已签到。")
        else:
            problems.append(f"{label} 今日无签到成功记录")
            lines.append(f"{label}：今日还没有签到成功的记录。")
        data["checkins"][key] = entry

    data["problems"] = problems

    # ---- write JSON for the dashboard page ----
    try:
        STATS_JSON.parent.mkdir(parents=True, exist_ok=True)
        STATS_JSON.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as e:  # noqa: BLE001 - JSON is a bonus, text briefing is primary
        print(f"（写 stats.json 失败：{e}）", file=sys.stderr)

    # ---- append today's snapshot to the public history file ----
    try:
        update_history(data, today)
    except Exception as e:  # noqa: BLE001 - history is a bonus, like stats.json
        print(f"（写 history.json 失败：{e}）", file=sys.stderr)

    # ---- output ----
    for p in problems:
        print(f"⚠ {p}")
    for ln in lines:
        print(ln)
    return 0


if __name__ == "__main__":
    sys.exit(main())
