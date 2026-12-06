#!/usr/bin/env python3
"""zodgame.xyz (ZodGame forum) daily sign-in.

Pure HTTP, no browser, no images/videos ever loaded. The site is a
Discuz! X3.4 forum with the DSU daily sign-in plugin (dsu_paulsign:sign).

Flow:
  GET  https://zodgame.xyz/plugin.php?id=dsu_paulsign:sign
         -> read the sign-in form: hidden formhash + mood radios (qdxq)
  POST plugin.php?id=dsu_paulsign:sign&operation=qiandao&infloat=1
         body formhash=<hash>&qdxq=<mood>
         -> claim the day's sign-in (reward: soy sauce bottles)
  GET  the sign-in page again
         -> confirm it now shows already-signed-in and the total days grew

The form only needs formhash + one mood value. The mood is fixed to kx
(happy, the first one) — it does not affect the reward; change MOOD below
to use another one (kx, ng, ym, wl, nu, ch, fd, yl, shuai).

If the page already shows "today signed in", the script exits early.
The sign-in day resets in the morning, so this runs once a day;
extra runs are harmless.

Secrets live in cookie.txt next to this script (chmod 600), the raw Cookie
header string. The script never prints cookie values.

Usage:
  python3 signin.py            # normal run (random 0-5 min delay first)
  python3 signin.py --no-delay # manual test run, no delay
"""
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(HERE, "cookie.txt")
LOG_FILE = os.path.join(HERE, "signin.log")

SIGN_URL = "https://zodgame.xyz/plugin.php?id=dsu_paulsign:sign"
POST_URL = "https://zodgame.xyz/plugin.php?id=dsu_paulsign:sign&operation=qiandao&infloat=1"
MOOD = "kx"  # fixed mood: kx (happy). Others: ng ym wl nu ch fd yl shuai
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


def fetch(url, cookie, data=None):
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Cookie": cookie,
        "Referer": SIGN_URL,
    }
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, r.read().decode("utf-8", "replace")


def page_text(html):
    text = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def total_days(text):
    m = re.search(r"累计已签到:\s*(\d+)\s*天", text)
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
        status, html = fetch(SIGN_URL, cookie)
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: GET sign-in page failed: {e}")
        return 2
    if status != 200:
        log(f"ERROR: sign-in page HTTP {status} (blocked or session expired?)")
        return 2
    if "Just a moment" in html and "challenges.cloudflare.com" in html:
        log("ERROR: Cloudflare challenge page, request blocked")
        return 2
    if "退出" not in html and "登录" in html:
        log("ERROR: not logged in (session expired? refresh cookie.txt)")
        return 2
    text = page_text(html)
    days_before = total_days(text)
    if "今天已签到" in text or "今天未签到" not in text:
        # already signed in today (the form is replaced by the signed-in state)
        if "operation=qiandao" not in html:
            log(f"already signed in today (total {days_before} days)")
            return 0
    m = re.search(r'name="formhash"\s+value="([a-z0-9]+)"', html)
    if not m:
        log("ERROR: no formhash found; page may have changed or already signed in")
        return 2
    formhash = m.group(1)
    body = urllib.parse.urlencode({"formhash": formhash, "qdxq": MOOD}).encode("utf-8")
    try:
        status2, html2 = fetch(POST_URL, cookie, data=body)
    except Exception as e:  # noqa: BLE001 - report and exit non-zero
        log(f"ERROR: sign-in POST failed: {e}")
        return 2
    if status2 != 200:
        log(f"ERROR: sign-in POST HTTP {status2}")
        return 2
    # confirm by re-reading the sign-in page
    try:
        _, html3 = fetch(SIGN_URL, cookie)
        text3 = page_text(html3)
    except Exception:  # noqa: BLE001 - confirmation is best-effort
        text3 = ""
    days_after = total_days(text3) if text3 else None
    if text3 and "今天已签到" in text3:
        if days_before is not None and days_after is not None:
            log(f"signed in: total {days_before} -> {days_after} days (mood {MOOD})")
        else:
            log(f"signed in (mood {MOOD})")
        return 0
    if text3 and "今天未签到" in text3:
        log("WARNING: POST returned 200 but page still shows not signed in; "
            "check manually (form may have changed)")
        return 2
    log("sign-in POST returned 200 (confirmation fetch failed, outcome unconfirmed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
