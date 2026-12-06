# zodgame — ZodGame 论坛每日签到

站点：https://zodgame.xyz
页面：每日签到 `https://zodgame.xyz/plugin.php?id=dsu_paulsign:sign`
（Discuz! X3.4 + DSU 每日签到插件 Ver 4.8.1）
奖励：每天签到一次，得酱油（瓶数随机，一般 2–5 瓶），累计天数涨签到等级。

原理（纯 HTTP，不用浏览器，不加载图片/视频）：
1. GET 签到页面，从签到表单里拿当前的 formhash，并确认今天还没签到。
2. POST `plugin.php?id=dsu_paulsign:sign&operation=qiandao&infloat=1`，
   body 为 `formhash=<令牌>&qdxq=<心情>`。
3. 再 GET 一次签到页面确认：应显示“今天已签到”，且累计天数 +1。

心情是必填的，固定用 `kx`（开心，第一个）。心情不影响奖励，
想换的话改 `signin.py` 里的 `MOOD`（可选 kx、ng、ym、wl、nu、ch、fd、
yl、shuai）。

注意：签到表单只在当天还没签到时才出现，签过之后页面就变成已签到状态，
所以表单字段必须在未签到时抓（令牌每次加载都会变，脚本每次现取）。

文件：
- `signin.py` — 脚本本体
- `cookie.txt` — 会话 cookie（原始 Cookie 头字符串，600 权限）
- `signin.log` — 运行日志
- `README.md` — 本站说明

定时：systemd user timer，每天 09:00（UTC+8）跑一次。
时间抖动：timer 有 RandomizedDelaySec=3600（触发后随机 0–60 分钟再跑），
脚本开头另有 0–5 分钟随机延迟，所以实际执行时间在 09:00–10:05 之间浮动。
脚本会先检查今天是否已签到，签过了就直接退出。
Persistent=true：机器在定时点暂停时，醒来会补跑一次。

手动跑：`python3 signin.py --no-delay`

会话过期时脚本会报错退出（日志里写明），这时在浏览器里重新登录，
把新的 cookie 导出来覆盖 `cookie.txt` 即可（保持 600 权限）。
