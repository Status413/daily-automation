# 每日自动化

每天自动做的三件事：Microsoft Rewards 跑批、三个网站每日签到、一个 iOS 风格仪表盘看结果。

## 包括什么

- **Microsoft Rewards**：`Microsoft-Rewards-Script`（上游开源项目，需另外下载）每天跑一次，拿搜索和任务积分。`scripts/rewards/rewards-scheduler.py` 是事件驱动的调度器，把跑批锚定在每天 06:00 美国太平洋时间；`scripts/rewards/briefing.py` 每天出一次中文简报。
- **每日签到**（纯 HTTP，不用浏览器）：`scripts/yhlol`（云尾图书馆）、`scripts/v2ex`（V2EX 每日任务领铜币）、`scripts/zodgame`（ZodGame 论坛签到）。
- **仪表盘**：`dashboard/index.html`，单文件静态页，iOS 风格。读三个 JSON 文件画主页和历史页。

## 目录

```
.
├── config.example.json      # Rewards 脚本的配置模板，复制成 config.json 再填
├── scripts/
│   ├── yhlol/               # 云尾图书馆签到 checkin.py
│   ├── v2ex/                # V2EX 领铜币 claim.py（需 curl_cffi）
│   ├── zodgame/             # ZodGame 签到 signin.py
│   └── rewards/             # 调度器 + 每日简报 briefing.py
└── dashboard/               # 静态仪表盘 + 示例数据（*.example.json）
```

## 配置

1. 复制 `config.example.json` 为 `config.json`，填你自己的账号和延迟。
2. 每个签到脚本旁边放自己的会话 cookie（`cookies.json` 或 `cookie.txt`，权限 600），从浏览器导出。cookie 只放本地，**绝不要提交到仓库**。
3. 环境变量（可选）：`DAILY_AUTO_HOME`（数据根目录，默认 `/data/home`）、`KEEPALIVE_WORKER_URL`（保活 Worker 地址）、`NODE_BIN`（Node 路径）。
4. 定时：用 systemd user timer 每天跑一次（签到脚本开头另有 0–5 分钟随机延迟；timer 可再加 `RandomizedDelaySec=3600` 做 0–60 分钟抖动）。

## 仪表盘

`dashboard/` 里三个 `*.example.json` 是示例数据（数字全是虚构的），打开 `index.html` 就能看效果。要接真实数据，把你自己的 `stats.json` / `friend.json` / `history.json` 放进去，并把 `index.html` 里 `load()` 的三个地址改过去。

## 隐私

仓库里没有任何真实账号、cookie、令牌、邮箱或服务器地址。`config.json`、`cookies.json`、`cookie.txt`、`*.log`、`sessions/`、`.env` 都在 `.gitignore` 里，提交前请再检查一遍。
