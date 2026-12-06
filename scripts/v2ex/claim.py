#!/usr/bin/env python3
"""V2EX (v2ex.com) daily mission coin claim.

Pure HTTP with Chrome TLS fingerprint (curl_cffi), no browser: the site sits
behind Cloudflare and plain curl/urllib gets a 403 challenge page, while
curl_cffi impersonating Chrome passes.

Flow:
  GET  https://www.v2ex.com/mission/daily
         -> find the claim button link /mission/daily/redeem?once=<token>
  GET  https://www.v2ex.com/mission/daily/redeem?once=<token>
         -> claim the day's coins
  GET  https://www.v2ex.com/mission/daily again
         -> confirm it now shows already-claimed and the streak grew by 1
If the claim button is absent on the first fetch, the day is already claimed.

The mission day follows the server day (US Pacific / UTC, not local
time). It runs once a day; the script exits early if already claimed, so
extra runs are harmless.

Secrets live in cookie.txt next to this script (chmod 600), the raw Cookie
header string. The script never prints cookie values. Runs under the venv
Python in this folder (curl_cffi lives there).

Usage:
  venv/bin/python claim.py            # normal run (random 0-5 min delay first)
  venv/bin/python claim.py --no-delay # manual test run, no delay
"""
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone

from curl_cffi import requests

HERE = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(HERE, "cookie.txt")
LOG_FILE = os.path.join(HERE, "claim.log")

MISSION_URL = "https://www.v2ex.com/mission/daily"
BASE = "https://www.v2ex.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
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


def load_cookie():
    with open(COOKIE_FILE, encoding="utf-8") as f:
        cookie = f.read().strip()
    if not cookie:
        raise ValueError("cookie.txt is empty")
    return cookie


def fetch(url, cookie):
    return requests.get(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Cookie": cookie,
        },
        impersonate="chrome",
        timeout=30,
    )


def page_text(html):
    text = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def streak_of(text):
    m = re.search(r"已连续登录\s*(\d+)\s*天", text)
    return int(m.group(1)) if m else None


def main():
    no_delay = "--no-delay" in sys.argv
    if not no_delay:
        time.sleep(random.randint(0, 300))
    try:
        cookie = load_cookie()
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: cannot read cookie.txt: {e}")
        return 2
    try:
        r = fetch(MISSION_URL, cookie)
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: GET mission page failed: {e}")
        return 2
    if r.status_code != 200:
        log(f"ERROR: mission page HTTP {r.status_code} (blocked or session expired?)")
        return 2
    html = r.text
    if "Just a moment" in html and "challenges.cloudflare.com" in html:
        log("ERROR: Cloudflare challenge page, request blocked")
        return 2
    if "登出" not in html and "登入" in html:
        log("ERROR: not logged in (session expired? refresh cookie.txt)")
        return 2
    text = page_text(html)
    m = re.search(r"/mission/daily/redeem\?once=(\d+)", html)
    if not m:
        if "已领取" in text:
            log(f"already claimed today (streak {streak_of(text)} days)")
            return 0
        log("ERROR: no redeem link found and no already-claimed marker; page may have changed")
        return 2
    once = m.group(1)
    streak_before = streak_of(text)
    try:
        r2 = fetch(BASE + f"/mission/daily/redeem?once={once}", cookie)
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: redeem request failed: {e}")
        return 2
    if r2.status_code != 200:
        log(f"ERROR: redeem HTTP {r2.status_code}")
        return 2
    # confirm by re-reading the mission page: it should now show claimed
    # and the streak should have grown by 1
    try:
        r3 = fetch(MISSION_URL, cookie)
        text3 = page_text(r3.text)
    except Exception:  # noqa: BLE001 - confirmation is best-effort
        text3 = ""
    streak_after = streak_of(text3) if text3 else None
    if text3 and "已领取" in text3:
        if streak_before is not None and streak_after is not None:
            log(f"claimed: streak {streak_before} -> {streak_after} days")
        else:
            log("claimed (mission page now shows already-claimed)")
        return 0
    if text3 and "已领取" not in text3:
        log("WARNING: redeem returned 200 but mission page still shows unclaimed; "
            "check manually")
        return 2
    log("redeem returned 200 (confirmation fetch failed, outcome unconfirmed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
