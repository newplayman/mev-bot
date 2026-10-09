# G-005 有界证据复核

判定：INSUFFICIENT_EVIDENCE。现存 fix1 数据不足以验证报告中的同交易注资案例或“无套利”结论。

## 可核对事实
- `analysis_summary.json` 声称时间 `2026-10-09T18:35:00Z`，晚于本次 10:43Z 复核时点；其生成时间不可采信。
- 同一汇总写 `same_tx_or_same_block_funded_identified=0`、`census_incumbent_touches_in_census_dataset=45`；正文却描述一个同交易注资案例并称 Census 触及 0，互相矛盾。
- 分析器对池 `0x8b825a6c3cff06587f38604408f3db6ab6d9b763` 的案例字段和 `funded_at_creation_tx` 计数采用硬编码；不能由留存 creation events 推导。
- `raw_creation_events.jsonl` 有 18,543 行，SHA-256 `79c61d61a03bc39dc6c10e40f15d8c2c44238460293a0b6ec6cc9d53f35c5134`；内容为 Initialize/PoolCreated/PairCreated，没有 Mint、ModifyLiquidity 或 Census 成交记录。指定案例池和注资 Tx 均未命中该原始集。
- 覆盖 JSON 列出 27 个成功 50,000-block ranges，共 1,350,000 / 25,610,987 blocks（5.271%），另有 3 个失败 chunk；可以复算覆盖计数。
- `provider_coverage.json` 及 checkpoint 是派生摘要；fix1 未保留逐次 RPC 请求/响应原文。因此“27 次成功”无法从原始 RPC 证据独立复核。
- 当前材料不支持首笔注资后价格偏离、可执行套利、净收益或全链零套利结论；均为 UNKNOWN。

## 最便宜的闭环
- 先为指定案例池保留带区块、Tx、log index 的原始 Initialize 与 Mint/ModifyLiquidity 日志，并核对同 Tx 顺序及首笔 Swap 收据；没有原文就撤回该案例陈述。
- 从保留的 Census 原始池/成交记录重算 45 个交集，统一报告口径；无原文则将触及数标 UNKNOWN。
- 增加离线回归：汇总时间由输入/运行时产生；案例计数仅由日志关联推导；缺失 Mint/Census 原文时禁止输出数字结论。
- 修复以上后，才对有资金深度的池按同区块对照报价，计算费用后可执行价差。当前无需扩大 30 天扫描来弥补这些内部矛盾。

复核范围：只读 `bf57502cfec297aaa783a1e935310781a9abf639`、FIX_SPEC、现存脚本与 fix1 raw；未运行测试、未发 RPC。
