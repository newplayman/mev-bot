[DONE] S1-P7-v3：S0/S1 oracle 标签已对齐，30 市场静态闸门矩阵与测试已交付。

- 采用方案 (a)：S0 `ALLOWED_ORACLES` 与 S1 `ORACLES` 同时增加精确标签 `morpho_chainlink_v2`。按规格，该标签由已审 registry 标明为 Morpho 官方 Chainlink V2 adapter；保留来源标签可追溯性，无需加载映射。
- 拒绝边界未放宽：`morpho_chainlink_v2_nonchainlink_feed`、`custom`、`UNKNOWN`、空/缺失标签在 S0 与 S1 均拒绝。
- 快照：`collateral_registry.live_snapshot.json` SHA-256 `588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6`；241 个市场中 30 个 approved，30/30 的 oracle 标签均为 `morpho_chainlink_v2`。
- S0 与 S1 oracle 闸：修复前均 0/30，修复后均 30/30。其余已核静态闸及逐市场拒绝原因见 `P7V3_GATE_MATRIX.json`。
- 单列整体拒绝项：S1 config `live=false` 当前阻止全部 30 个市场发送；hard-false 的 `pausable_or_blacklist` 拒绝 7/30、`upgradeable_proxy` 拒绝 22/30（S0/S1 均 fail closed）。未改这些闸。
- 静态深度证据：30/30 有 `depth_200` 与 `depth_500` 通过标记；市场快照不能验证实时 quote freshness、候选级 repay/profit/minProfit、余额/nonce/baseFee、链上 prelaunch 状态，矩阵列为动态/候选级检查。
- 代码与测试 SHA-256：`opportunity_generator.py` `349c0b47d509a794576dd68011295bb9b357c34992a0b211d2cc0e28b4c62fde`；`s1_gates.py` `a328087ad18fefbc59cb7a2ad27c189bd6076f7484b552203c89fa29da15ad3b`。
- 新增测试 `test_p7v3_oracle_alignment.py` SHA-256 `95b6ed3fe43f583a2bb7ec88ca5d2359e679ec89ba1fbe37cf2f8758c48dafdf`；真实 approved oracle 字段夹具 `p7v3_approved_oracle_markets.json` SHA-256 `a02939b262f26847fe49c972617239b88341aba98afbdd3edb9c64750d0d8ade`。
- 矩阵 `P7V3_GATE_MATRIX.json` SHA-256 `0346cf1515438f648efcba753a1ca980c5f0a2d9676a0933a430283561b359d5`。
- sender 全量：`cd tools/base_liq/sender && python3 -m unittest` → `Ran 106 tests in 1.299s; OK`。
- S0 指定套件：`cd tools/base_liq && python3 -m pytest -q research --ignore=research/test_g4_s0_recall.py --ignore=research/test_g5_s1_viability.py` → `94 passed in 2.92s`。
- 本任务只读快照与本地代码/测试；未部署、未启动 sender、未广播、未 SSH、未连接 RPC。
