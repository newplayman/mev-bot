# P7 崩盘档实现 一级审核（2026-10-12 ~17:58Z）——代码 PASS，待 fork 彩排

- 一级实跑：`cd tools/base_liq/sender && python3 -m unittest` → `Ran 102 tests ... OK`。
- 逐项核对（对照 `specs/S1-P7-CRASH-TIER.md` 与用户 17:35Z 授权）：
  - 全局止损先于一切：`sender.py:410-421` 先查余额 <\$40（`check_s1_balance`）与累计净亏 \$10（`check_net_loss`，触发写 breaker 文件），之后才选档、过滤机会。✔
  - 崩盘档进入：`crash_gate.py:318-332` 须 P7 已锁停且为崩盘日；`off` 拒、`cooling` 拒、`armed→active` 记事件并通知。✔
  - 上限写死：`s1_gates.py:11-18` 常量（\$4 / \$6 / 合计 \$10 / repay \$200 / 深度 3× / 10 分钟 10 次 / 冷却 1800 s），配置覆盖会被拒（`sender.py:222-232`）。✔
  - 合计 \$10 与崩盘档 \$6 两道 gas 闸同时生效：`sender.py:747-751`。✔
  - minProfit = max(5×gas, \$10)：`s1_gates.py` `calculate_crash_tier_min_profit`，Decimal、向上取整、价格/精度 fail-closed。✔
- 观察（不阻断，偏保守）：带 `--crash-tier-ack` 启动的 sender 每次都按崩盘档判定（`sender.py:424`），平静期一律被拒，不会转普通档；普通档须不带 ack 另起。
- 剩余验收：c2-gen 跑 `fork_rehearsal_crash.py`（10/08 波 fork：进入崩盘档 → 1 笔成功 → 人为 1 笔净亏 → 冷却触发），贴证据后一级终验。部署 / 开 LIVE 仍以 G4 通过为前置，并须用户本人在 t2-c112 下令。

## 更正（17:55Z）：代码 PASS 撤回，退回修复
- c2-gen fork 彩排实跑 BLOCKED：`sender.py:377` 崩盘档退出对账调用 `subprocess.run`，但未 import `subprocess`——102 个单测因 mock 掉了对账调用而没覆盖到，一级逐项审也漏了。已退 codex 补 import + 加**不 mock 的**退出对账单测；修后 c2 重跑彩排，一级再终验。
- 教训：单测全绿不等于真实路径能跑，涉及子进程/外部调用的分支必须有不 mock 的测试或彩排证据才能 PASS。
