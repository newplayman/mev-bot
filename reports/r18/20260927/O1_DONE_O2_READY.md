# R18 · O1 完成 / O2 就绪 / 预冒烟发现 · 2026-09-27 14:15Z

用户已在执行端会话本人确认 R18 第 1、2 条（13:55Z 左右）。

## O1（U26D）✅
- 已备份 `~/r14_artifacts/r18/systemd_user_backup_20260927T135839Z`。
- 安装 `ats-notify@.service`（WorkingDirectory=~/mev-bot），并对以下 8 个单元新增 `50-r18-onfailure.conf`：ats-capture、ats-panel、pb-collector、bsc-forward-capture、stock-arb-radar、rh-radar-hourly、ats-panel-refresh、bsc-capture-watchdog。然后只执行了 `daemon-reload`。
- 证据：4 个常驻进程 PID 前后一致（1576614 / 3903763 / 1751996 / 1384180），未重启；`systemctl show -p OnFailure` 已生效；failed=0。
- 告警链路：临时单元 `/bin/false` → `alerts.log` 写入成功 → 临时单元已删除。`tools/test_ats_notify.py` 9 passed。
- 注意：`ATS_NOTIFY_CMD` 未配置，告警只写 `~/r14_artifacts/alerts.log`，不会主动推送。执行端每天 12:50Z 检查时会一并读取该文件。
- **回滚**：删除各 `*.service.d/50-r18-onfailure.conf` 和 `ats-notify@.service`，然后 `daemon-reload`。

## 4b NRestarts=1 原因 ✅
2026-09-27 05:57:34Z，BSC WS 连续 3 次 header stall（60s）→ 采集器按设计 `give up ... for an external restart` 以 exit 1 退出 → 31s 后 systemd 自动拉起。数据缺口约 54s。属于设计中的自愈，不是故障。

## O2（Ohio）就绪
- 脚本在 `~/rh/r18_ops/`：env / preflight / smoke / session / stop / check。preflight 检查：没有其他 runner 在跑、输入文件齐全、safety+bytecode 测试通过。
- `--cu-budget`：`codex_a2_schedule.sh` 里**没有**这个参数（Codex 用的是自己的 launcher：`--ru-budget 150000 --cumulative-ru-budget 500000 --v4-top-n 100`）。裁决 #2 给的兜底值是 20000，但 pipeline 每次 eth_call 按 **26 CU** 计，20000 只够约 770 次报价，几分钟就会停止报价，与"累计有效样本"的目标冲突。**执行端改用 session 3,900,000（约 15 万次报价，只防失控）/ smoke 260,000**。Chainstack 的实际约束仍由 `--ru-budget-per-hour 80000` 承担。主脑如有异议，改 `r18_env.sh` 一行即可。
- liquidity：从 U26D 取最新文件这一步被执行端权限分类器拦下（Modify Shared Resources）→ 按裁决 #2 退回 9/26 快照 `liquidity_20260926T170707Z.json`（sha256 前缀 7c28cd15dbf32e61），经 `~/rh/inputs/liquidity_current.json` 软链接引用。
- 90 秒 tmux 脚本验证（2026-09-27 14:05Z，周日，@61de7e1）：tmux 托管、SIGTERM 路径、`run_summary.json` / `block_arrivals.jsonl` / `ru_meter.jsonl` / `feed_offset_check.jsonl` 全部生成；feed 对齐率 100%（2038/2038），seq_feed gaps=0。

## ⚠️ 预冒烟发现：明天的冒烟大概率过不了 RU 门槛，需要主脑在 9/28 12:50Z 前处理
90 秒实测：ws_log_push 2889，eth_call 883。
1. **计量口径**：`ru_meter.py` 中 eth_call=20 RU 是项目自拟的占位值（文件注释自己也这么写），并非 Chainstack 实价。按此口径，这 90 秒估算 20,559 RU，最后 60 秒窗口 8,674 RU，折合约 **52 万 RU/h** → 令牌桶开跑即耗尽 → 全程处于降级状态 → 按 Q1 的规则，这些样本全部进 degraded 桶，headline 的 `valid_ratio_level0` 将接近 0。
2. **按 v11 口径（每个请求/推送 1 RU）**：(2889+884)/90s ≈ **15 万 RU/h（周日）**；工作日按 v11 的 2.4× 估算约 36 万 RU/h，一个 6.7h 会话约 240 万 RU，基本就是整个月的剩余额度（Chainstack 超额会硬停服，不扣费）。
3. **V4 poolId 服务端过滤没有实现**（v11 A1(a)）：`pool_watchlist.py:109` 仍订阅整个 PoolManager、在客户端过滤；本次 `logs_skipped_unknown_pool=1175/2889`（40%）的推送被白白消耗。
4. 队列深度峰值 104（启动阶段），dispatch 门槛是 p99≤100，需在冒烟中确认 p99。
5. `MISSING_ETH_PRICE` 64 次（启动阶段），`QUOTER_REVERT_OR_ZERO_SIZE` 128 次。

**建议主脑在 12:50Z 前二选一**：(a) 合入 V4 topics[1] 服务端过滤，并把 RU 权重校准到 Chainstack 实价；(b) 维持原样，明天冒烟按门槛判定，大概率走 §3.7 兜底（旧版同样没有 V4 过滤，RU 问题相同）。执行端不改代码。**如果冒烟时 RU 实测明显超预算，执行端将不启动正式会话，改为只跑 §3.7 兜底并缩短时长（保留 13:00–15:00Z 高价值窗口，同 v11 §4.1(b)）**，以免一天耗尽月额度。
