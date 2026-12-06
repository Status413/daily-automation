# v2ex — V2EX 每日登录奖励领铜币

站点：https://www.v2ex.com
页面：日常任务 `https://www.v2ex.com/mission/daily`
奖励：每天领一次铜币（数量随机，连续登录天数会累积）。

原理（纯 HTTP，不用浏览器，不加载图片/视频）：
1. GET 日常任务页面，从领取按钮里拿一次性令牌
   `/mission/daily/redeem?once=<token>`。
2. GET 这个链接完成领取。
3. 再 GET 一次任务页面确认：应显示“已领取”，且连续登录天数 +1。

注意：本站在 Cloudflare 后面，普通 curl/urllib 会被 403 拦截。
脚本用 curl_cffi 模拟 Chrome 的 TLS 指纹才能通过。curl_cffi 装在
本目录的 venv 里（`venv/bin/python`），不要用系统 python3 直接跑。

任务日期跟的是服务器日期（美国太平洋/UTC，不是本地时间）。
脚本会先检查今天是否已领，领过了就直接退出，多跑无害。

文件：
- `claim.py` — 脚本本体
- `cookie.txt` — 会话 cookie（原始 Cookie 头字符串，600 权限）
- `claim.log` — 运行日志
- `venv/` — Python 虚拟环境（含 curl_cffi）

定时：systemd user timer，每天 09:00（UTC+8）跑一次。
时间抖动：timer 有 RandomizedDelaySec=3600（触发后随机 0–60 分钟再跑），
脚本开头另有 0–5 分钟随机延迟，所以实际执行时间在 09:00–10:05 之间浮动。
Persistent=true：机器在定时点暂停时，醒来会补跑一次。

手动跑：`venv/bin/python claim.py --no-delay`

会话过期时脚本会报错退出（日志里写明），这时在浏览器里重新登录，
把新的 cookie 导出来覆盖 `cookie.txt` 即可（保持 600 权限）。
