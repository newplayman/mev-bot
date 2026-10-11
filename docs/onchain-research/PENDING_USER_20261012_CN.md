# 等用户本人确认的事项（一级，2026-10-11 夜，08:05 简报时一并推送）

1. **C006 定时探针：移走新机 `~/rh/secrets/PROBE_STOP`**（2026-10-11 ~19:58Z）
   - 现状：codex 已实现并被动部署（分支 `liq/c006-timed-autofire` @f8e7f943，23 passed，c2-liq 验收），watcher 未启动；PROBE_STOP 存在时 watcher 会拒绝预飞和发送。
   - 一级核实：新机上只有 10/5 旧脚本 `~/rh/probe_e6aee87|probe_228b082/tools/live/send_path_probe.py`（未运行）和 C006 watcher 会读它；没有 cron、没有探针进程、没有相关 systemd 服务。
   - 一级建议：改名（可逆）`mv ~/rh/secrets/PROBE_STOP ~/rh/secrets/PROBE_STOP.off-<UTC>`，紧急停止用 `touch ~/rh/secrets/PROBE_STOP`；LIVE_STOP 不动。
   - 为什么要你确认：一级执行这一步被自动模式分类器判为"削弱安全"拦截，口头授权在对话里不被认可。做法二选一：你在终端执行上面这行 `mv`；或在 t2-liq 窗口告诉 codex"按 ops/c2/liq/INBOX.md 的 C006 裁决改名 PROBE_STOP 并启动守候"。
2. 时刻表源已定为 Mac 事件桥推送，不给新机发 AMD 的 key（无需你操作）。
3. **RH 股票代币池能否计入 R-046 收益（PLAN §4 政策确认）**（2026-10-11 ~22:45Z）
   - C012：R-046 中档工程（1.5–3 人日）加权日均约 $50.09（盘中 $68.73）；但前 150 个池里有 72 个是股票代币池，剔除后中档只有 $34、全档（6.5–10.5 人日）$38，不过线。
   - 需要你确认：按你的司法管辖，能否在 RH 链上与股票代币池做套利交互。一级已让中档工程先开工（离线、不动钱），终判 10/13 02Z 会给出两种口径。
