# S1-P7-v5：cbBTC / weETH 放宽 + 日 gas 合计 $50（c2-gen 2026-10-13T05:2xZ；用户裁决 PROPOSAL §12（第 85–89 行），一级 05:15Z）
**用户原话**："cbBTC和weETH都放宽，日gas上限用$50，热钱包资金暂不动，要做S1冒烟"。
**基线**：P7-v4 d78d4d5e（`tools/base_liq/collateral_policy.py` 共享发行方地址白名单；矩阵 `ops/t2/c112/P7V4_GATE_MATRIX.json` 8 / 23 / 27）。基准注册表快照 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json`（sha 588bb46c）。
**任务**
1. **weETH**：把 `0x04C0599Ae5A44757c0af6F9eC3b93da8976c150A`（发行方 ether.fi）加入 `ISSUER_PROXY_ALLOWLIST`，附官方地址依据（ether.fi 官方文档 / 部署表链接）；地址先与注册表 market_params.collateral_token 逐字核对。
2. **pausable_or_blacklist**：对发行方白名单内的地址放宽（cbBTC、weETH，以及白名单内其他地址），白名单外仍要求 false。逻辑放进 `collateral_policy.py`（例如 `pausable_allowed(policy, addr)`），S0 `opportunity_generator.py`（`_policy_result` 与 `build_templates` 两处）和 S1 `s1_gates.py` 共用。白名单条目可以分别标注豁免了哪几项（proxy / pausable），默认两项都豁免，写清楚。
3. `fee_on_transfer`、`rebasing`、`transfer_hooks`、`verified_contract`、ORACLES、深度倍数、repay 规则、minProfit **不变**。
4. **日 gas 闸**（`s1_gates.py:13-15`）：`TOTAL_DAILY_GAS_CAP_USD` 10 → **50**、`NORMAL_DAILY_GAS_CAP_USD` 4 → **20**、`CRASH_TIER_DAILY_GAS_CAP_USD` 6 → **30**。仍是代码常量，**不得**经配置或命令行调高（若 s1_config.live.json 有对应字段，只允许 ≤ 常量，超出即报错）。同步更新 `sender.py` / `crash_gate.py` / `reconcile_daily.py` / `s1_monitor.py` / `prelaunch_check.py` 中引用旧数值的地方和文案（全仓 grep `10.0`、`$10`、`4.0`、`6.0` 与 gas 闸相关的用法，逐处确认）。
5. **不改**：余额 <$40 停机（`s1_gates.py:146`）、累计净亏 −$10 止损（`s1_gates.py:144`）。在报告里写明：热钱包不动时，这两条会让实际可用 gas 约为 $10。
6. **矩阵**：重出 `ops/t2/c112/P7V5_GATE_MATRIX.json`，目标 30/30 通过全部静态闸；仍被拒的逐个写原因。
7. **测试**：weETH / cbBTC 真实注册表条目通过（S0、S1 各一套）；白名单外的 pausable 或 proxy 仍拒；fee / rebasing / hooks 仍拒；日闸边界（普通 $20、崩盘 $30、合计 $50 恰好用满与超出 1 美分）；配置无法调高常量；止损 / 余额线回归不变。S1 全量 `python3 -m unittest`（tools/base_liq/sender）+ S0（在 tools/base_liq 下 `python3 -m pytest -q research --ignore=research/test_g4_s0_recall.py --ignore=research/test_g5_s1_viability.py`）贴尾行。
**范围**：只写代码 + 测试 + 报告。不部署、不起 sender、不广播、不 ssh、不连 RPC（冒烟准备是下一单，等本单验收）。
**交付**：`ops/t2/c112/REPORT-S1-P7-V5.md`（≤40 行：白名单变化与依据、闸门常量前后、矩阵通过数、改动文件 git blob SHA、测试尾行）+ `P7V5_GATE_MATRIX.json` + t2-notify。
