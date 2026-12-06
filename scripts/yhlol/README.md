# yhlol — 云尾图书馆每日签到

站点：https://yhlol.top
页面：个人中心 `?page=account`
奖励：每日签到 +20 经验、+10 积分，一天一次，北京时间零点重置。

原理（纯 HTTP，不用浏览器，不加载图片/视频）：
签到是访问即自动的——服务器在加载个人中心页面时就发放当天的签到奖励
（growth.js 里也有一个签到按钮，但那只是后备触发；页面渲染出来时通常
已经显示“✓ 今日已签到”）。实测：签到在脚本加载页面的那一秒就被记上了。
所以脚本的做法是：
1. GET 个人中心页面（这一步本身就会触发签到），从 `cloudtail-growth-boot`
   里拿 csrf 令牌和当前状态。
2. 如果今天已签到，直接退出；否则 POST `/cream/?page=mobile-api&op=signin`，
   body 为 `csrf=<令牌>`，带上会话 cookie（后备触发）。

文件：
- `checkin.py` — 脚本本体
- `cookies.json` — 会话 cookie（浏览器导出格式，600 权限）
- `checkin.log` — 运行日志

定时：systemd user timer，每天 00:10 新加坡时间（16:10 UTC）跑一次。
时间抖动：timer 有 RandomizedDelaySec=3600（触发后随机 0–60 分钟再跑），
脚本开头另有 0–5 分钟随机延迟，所以实际执行时间在 00:10–01:15 之间浮动。
脚本会先检查今天是否已签到，签过了就直接退出。
Persistent=true：机器在定时点暂停时，醒来会补跑一次。
脚本开头另有 0–5 分钟随机延迟。

手动跑：`python3 checkin.py --no-delay`

会话过期时脚本会报错退出（日志里写明），这时在浏览器里重新登录，
把新的 cookie 导出覆盖 `cookies.json` 即可（保持 600 权限）。
