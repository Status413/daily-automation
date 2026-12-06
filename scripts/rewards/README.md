# rewards — 每日简报脚本

`briefing.py`：给 Muse 每天 20:00（新加坡时间）的 Rewards 简报出数。
不跑批、不改任何东西，只读本地数据：

- Rewards dashboard 的 SQLite（只读打开）：最新一次跑批的起止时间、
  得分、余额、结果，以及账号状态。
- 调度器日志（`rewards-scheduler.log`）：下次跑批时间、有没有 ERROR / 长跑告警。
- `systemctl --user is-active rewards-scheduler.service`：调度器服务状态。
- `../yhlol/checkin.log`：云尾图书馆今天签到没有。

输出是现成的中文简报，异常情况前面会带 ⚠。Muse 的 20:00 定时任务
直接 SSH 跑这个脚本，把输出发给你。

跑批本身是全自动的（调度器 + Keepalive Worker），这个脚本只是“看一眼”。

## 运行

```bash
python3 /data/home/scripts/rewards/briefing.py
```

失败时返回非零退出码并打印原因，不会静悄悄地出空简报。

## 时间

机器时钟是 UTC，脚本里统一换算成新加坡时间显示。
跑批锚定在每天 06:00 美国太平洋时间，新加坡时间约是前一天晚上 22:00
启动、当天早上结束，所以 20:00 的简报汇报的是前一晚启动的那次跑批。
