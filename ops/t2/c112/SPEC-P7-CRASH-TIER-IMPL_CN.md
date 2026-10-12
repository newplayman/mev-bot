# P7 崩盘档实现（c2-gen 2026-10-12T17:5xZ；用户 17:35Z 授权"同意"）
规格：ops/c2/gen/specs/S1-P7-CRASH-TIER.md（0aed56c7，SHA256 8ae98083…）第 2 节参数 + 第 3 节 1–7。补充：两档合计日 gas 总闸 = $10（普通档 $4 + 崩盘档 $6）；累计净亏 −$10 止损、余额 <$40 停机不变且全局最高优先。
**范围**：只写代码 + 测试。不部署、不升级合约、不起 sender、不开 LIVE、不签名不广播。规格任何偏离先报 c2，不得放宽参数。
交付：
- 改动文件（crash_gate.py / s1_gates.py / sender.py / reconcile_daily.py / s1_monitor.py / run_s1.sh / 测试）；正例 fixture 只用真实录制（sender/fixtures/base_morpho_liquidations_20261008_burst.jsonl 等），手写只作反例；通知函数全程 mock 并断言未调用真实 t2-notify。
- 第 8 项 fork 彩排脚本（扩展 fork_rehearsal.py 或新 fork_rehearsal_crash.py）：进入崩盘档（锁停 + ack）→ 1 笔成功 → 制造 1 笔净亏 → 30 分钟冷却触发；由 c2 用本地计数代理运行。
- 跑 `cd tools/base_liq/sender && python3 -m unittest`（全量，不只新增类）贴尾行；写 ops/t2/c112/REPORT-P7-CRASH-TIER.md（改动文件 + 各文件 SHA-256 + 测试尾行）+ t2-notify。
