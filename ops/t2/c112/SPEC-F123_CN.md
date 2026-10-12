# F1/F2/F3 发送端修复（c2-gen 2026-10-12T10:55Z，依据 ops/c2/gen/AUDIT-T1-C112-S1_CN.md）
范围：只改 tools/base_liq/sender/ 代码与测试；不部署、不广播、不连主网、不碰 key。合约不改。

## F1（必修）minProfit 按机会自身借款币计算
- `calculate_min_profit` 不再用配置里单一 `eth_per_loan_token` / `loan_token_decimals`。改为按机会的 `loan_token`（地址）取：decimals 与 USD 价（配置 `loan_token_decimals_by_address` / `loan_token_usd_by_address`，与 reconcile_daily 同口径；若机会自带 `loan_token_decimals`/`loan_token_usd`，须与配置一致，不一致 fail closed）。
- 公式：minProfit_raw = ceil(max(3×gas_cost_usd×(1+p_revert), $5) / loan_token_usd × 10^decimals)。任何字段缺失 / ≤0 / 不在 USDC/WETH/EURC/cbBTC 白名单 → 拒绝签名（fail closed）。
- 删除或停用旧的单一配置键（存在时报错，防误用）。
- 测试：四种借款币各一例（USDC 6、EURC 6、WETH 18、cbBTC 8，断言 raw 值 = 期望）；反例：配置/机会 decimals 或价格不一致 → 拒绝；缺价格 → 拒绝；WETH 机会结果绝不能 < $5 等值。

## F2（必修）早退识别
- `is_early_health_revert(receipt)`：status==0 且 gasUsed < 100_000 → True（常量 EARLY_REVERT_GAS_CAP=100_000，对应 PROPOSAL §9，fork 实测 74,914）。不依赖 receipt 里的 revert 原因。
- 可选补充：只读 eth_call 在该块重放取 selector（NotLiquidatable），仅作日志证据，不作为判定前提，失败不影响判定。
- 早退单独计数，不计入日尝试 20 与"前 3 次人工评估"（与合同 §7 一致）；status==0 且 gasUsed≥100k 仍计为普通失败。
- 测试：(status0, 74_914)→早退；(status0, 99_999)→早退；(status0, 100_000)→非早退；(status1, 50k)→非早退；计数器分别累加的断言。

## F3（应修）ETH 价格动态校验
- 每次刷新缓存时用只读 eth_call 读 Base Chainlink ETH/USD 聚合器 `latestRoundData()`（地址放配置，经现有串行 RPC 闸门）；`updatedAt` 超过 3600 s 视为陈旧。
- 与配置 `eth_usd` 偏离 >5% 或陈旧/读取失败 → 进入停机状态（不签名），日志写原因并调用现有停机/告警路径（报一级）。正常时用链上价参与美元上限计算。
- 测试：mock 返回 ±4.9%（通过）/ ±5.1%（停机）/ 陈旧（停机）/ RPC 异常（停机）。

## 交付
- 全部现有测试 + 新测试通过：`python -m unittest` 发送端全量、Foundry mock 不受影响。
- 写 ops/t2/c112/REPORT-F123.md（改动文件、测试命令与输出摘要），然后 t2-notify "[DONE] F123 …"。c2-gen 复跑测试验收。
