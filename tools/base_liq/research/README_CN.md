# C112 (a)1 / (a)3 / S0 离线运行接口

三个 runner 均默认使用 `${C112P_PYTHON:-$HOME/base/c112p/venv/bin/python}`；输出默认写入 `$HOME/base/c112/`。不会访问密钥以外的个人数据。

## (a)1：Flashblocks 被动排序

在新机运行 `bash tools/base_liq/research/run_a1.sh`。程序只连 `wss://mainnet.flashblocks.base.org/ws`，不发 JSON-RPC。达到 200 个含至少两笔可解码交易的 `(block,index)` 子块后退出；每行包含 base fee、有效 priority fee 列表、降序反转数和解码错误数。输入取 `diff.transactions` 原始签名交易；index 0 的 base fee 供该块其他 index 使用。若订阅超时或连接出错，命令失败并保留已写 JSONL。

## (a)3：10/08 transmit 块内位置

在 U26D 执行 `bash tools/base_liq/research/run_a3.sh`。缺省窗口为 52340933–52346290，按区块范围查 Chainlink `NewTransmission`，再按每个含日志区块读取完整区块和 receipts。请求全局间隔至少 1 秒、串行；任意 HTTP 4xx（含 429）或 RPC 错误均停止，不重试。JSONL 输出每条 transmit 的 tx index/总数、tx 前累计 gas 分位、整块 gas fill。历史 sub-block 边界不可得时，`tx_index/total_transactions` 仅为位置代理。可用 `C112_A3_RPC` 更换为 c2 已批准的公共 HTTPS RPC。

## S0：影子签名（不广播）

c2 在新机为每个机会准备 `$HOME/base/c112/s0/candidates.jsonl`，每行字段：

`event_id, chain_id(8453), nonce, to, data(0x hex), gas, max_fee_per_gas, max_priority_fee_per_gas, base_fee_per_gas, candidate_frame_index, candidate_frame_priority_fees_wei[]`

可选字段 `actual_winner_tx_hash, actual_winner_index` 供逐对比较。交易 value 固定为 0。运行 `bash tools/base_liq/research/run_s0.sh`；私钥仅从 `$HOME/base/secrets/probe_key` 文件以 0600 模式读取。程序只输出 signer 地址、签名交易 hash、priority fee、模型预测位置和耗时，不落盘签名原文；模块不包含 RPC、WebSocket 或广播调用。fee-rank 是按给定候选子块费用列表计算的反事实位置，不代表链上实际 inclusion。S0 输入生成与机会观测由 c2 提供。
