#!/usr/bin/env python3
"""yhlol.top (云尾图书馆) daily check-in.

Pure HTTP, no browser: GET the account page for a fresh CSRF token, then
POST the sign-in API. The server only rewards once per day (resets at
00:00 Beijing time), so this runs once a day shortly after midnight.

Flow (from the site's own growth.js):
  GET  https://yhlol.top/?page=account
         -> parse the cloudtail-growth-boot JSON for `csrf` + `growth`
  POST https://yhlol.top/cream/?page=mobile-api&op=signin
         body: csrf=<token> (application/x-www-form-urlencoded)
         -> JSON {ok, growth{points, xp, level, checked_in}, message}

Secrets live in cookies.json next to this script (chmod 600), in the
browser-export JSON format [{name, value, domain, ...}]. The script never
prints cookie values. If the session expires, it logs an error and exits
non-zero so the failure is visible in the log; refresh cookies.json then.

Usage:
  python3 checkin.py            # normal run (random 0-5 min delay first)
  python3 checkin.py --no-delay # manual test run, no delay
"""
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
COOKIES_FILE = os.path.join(HERE, "cookies.json")
LOG_FILE = os.path.join(HERE, "checkin.log")

ACCOUNT_URL = "https://yhlol.top/?page=account"
API_URL = "https://yhlol.top/cream/?page=mobile-api"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
SGT = timezone(timedelta(hours=8))


def log(msg):
    ts = datetime.now(SGT).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts} SGT] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_cookie_header():
    with open(COOKIES_FILE, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        parts = [f"{c['name']}={c['value']}"
                 for c in data if c.get("name") and c.get("value")]
    elif isinstance(data, dict):
        parts = [f"{k}={v}" for k, v in data.items()]
    else:
        raise ValueError("cookies.json format not recognised")
    if not parts:
        raise ValueError("no cookies in cookies.json")
    return "; ".join(parts)


def http_get(url, cookie):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Cookie": cookie,
    })
    with urllib.request.build_opener().open(req, timeout=30) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def http_post_signin(cookie, csrf):
    body = urllib.parse.urlencode({"csrf": csrf}).encode()
    req = urllib.request.Request(
        API_URL + "&op=signin", data=body, method="POST", headers={
            "User-Agent": UA,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": cookie,
        })
    with urllib.request.build_opener().open(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    no_delay = "--no-delay" in sys.argv
    if not no_delay:
        # small random delay so the run doesn't hit at the exact same second daily
        time.sleep(random.randint(0, 300))
    try:
        cookie = load_cookie_header()
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: cannot read cookies.json: {e}")
        return 2
    try:
        _status, html = http_get(ACCOUNT_URL, cookie)
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: GET account page failed: {e}")
        return 2
    m = re.search(
        r'<script type="application/json" id="cloudtail-growth-boot">(.*?)</script>',
        html, flags=re.S)
    if not m:
        log("ERROR: no growth data on page (session expired? refresh cookies.json)")
        return 2
    try:
        boot = json.loads(m.group(1))
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: cannot parse growth data: {e}")
        return 2
    growth = boot.get("growth", {})
    csrf = boot.get("csrf")
    if growth.get("checked_in"):
        log(f"already checked in today ({growth.get('server_day')}): "
            f"{growth.get('points')} points, {growth.get('xp')} xp, "
            f"Lv.{growth.get('level')}")
        return 0
    if not csrf:
        log("ERROR: no csrf token on page")
        return 2
    try:
        result = http_post_signin(cookie, csrf)
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: signin POST failed: {e}")
        return 2
    if result.get("ok") is False:
        log(f"ERROR: signin rejected: {result.get('message') or result.get('error')}")
        return 2
    g = result.get("growth", {})
    log(f"signed in: {result.get('message') or ''} "
        f"points={g.get('points')} xp={g.get('xp')} "
        f"level={g.get('level')} checked_in={g.get('checked_in')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
