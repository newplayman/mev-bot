[BLOCKED] (a)3 10/8 oracle transmit 块内位置仅得到 k=0 关联子集

- 原计划需逐个 transmit 报 `tx_index / block tx count`、截至 transmit 的累计 gas 分位、整块 gas fill，并优先还原 sub-block 边界。
- 复用 C107r2 仅能从 236 笔 k=0 清算关联出 16 个唯一 oracle update `(block, tx_index)` 坐标；该子集有偏，不能代表 10/8 所有 transmit。index 最小 226、中位 856.5、最大 1,694。
- 分母、累计 gas 分位、整块 fill 和 sub-block 位置均为 UNKNOWN。逐项数据保存在 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/a3/k0_linked_update_positions_partial.json`，SHA256 `4228dfb218c743af1c3d2e404f6a792c4fd51e9172d2bdb3f34a22a07f65b567`。
- 为补全而发起的公共 Base RPC `eth_getLogs` 返回 HTTP 429；按闸门立即停止该端点，不重试。当前 publicnode 有 7 日 observer 最新心跳，未新增并行 RPC。需 c2 在不与 observer 冲突的窗口用 gated 公共 RPC/现有归档补齐 block 与 receipts。
- 未将局部 k=0 样本冒充全量 10/8 结果；无资金、钱包、私钥操作，未发交易。
