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

## E1：出价经济学

c2 主机运行 `bash tools/base_liq/research/run_e1.sh`。需设置 `C112_E1_C107_DIR`（包含 `out/` 与 `r2/`）、`C112_E1_A4_JSON`、`C112_E1_K_RESULTS`、`C112_E1_EXITNET`；可选设置 `C112_E1_OUT` 与 `C112_E1_OBSERVATION_DAYS`。默认输出 `$HOME/base/c112/e1/e1_summary.json` 和 `e1_events.jsonl`。

Crash 事件取 C107 10/08 winners 与 k distribution 的 txhash 交集，仅 k=0/1；k0 费用优先用 a4 同 txhash 逐笔记录。所需 priority fee = 实测费 +1 wei；费用含该 tip、base fee 和 receipt L1 fee，利润采用 C107 gross bonus（未扣退出滑点）。Quiet 事件取 C1/C2 txhash 相交、k=0/1 且非 10/08 的机会，按同 k 的 C107 费率样本逐项模拟，输出候选级期望胜场。Quiet 事件缺少 baseFee/tip 拆分，净额为保守下界（历史总 gas 已扣，再扣模拟 tip）。每组同时输出 k0/k1。

月净 = 所给事件样本净额 × 30 / 观察窗口日数（由 exitnet 首末日期推导，或显式覆盖）；Crash 只有一个观察波，线性月化不代表崩盘频率预测。所有假设、输入覆盖与筛除计数写在 summary JSON。
# C112 G1 机会模板生成器

`opportunity_generator.py` 是离线文件处理器：读取 7d observer 的 `positions_liq.jsonl`、路由报价 JSONL 与 `collateral_registry.initial.json`，按 `(market_id, borrower)` 精确连接，输出可供 S0/S1 adapter 消费的机会模板。S1 sender 可直接消费携带当前 `signal` 的行；S0 消费前由现有 feed adapter 补齐目标 flashblock 与预取好的交易信封字段。它不访问 RPC/WS、不签名、不广播，也不读取 key。

注册表初版是**人工审核队列**：根据本机挂载的 observer 快照列出出现过的 market_id 和频次，不臆测 token 地址、抵押品属性或预言机来源。每行默认 `review_status=pending`、`s0_shadow_allowed=true`、`s1_eligible=false`。S0 可生成 shadow-only 模板；S1 只有在逐市场补齐已核验 market_params、抵押品硬过滤证据、tier、预言机类型，并经人工审核显式标记 `approved` 与 `s1_eligible=true` 后才会开放。机会模板会携带 `s1_eligible`，发送端 S1 闸门要求其显式为 true。

路由报价每行必需字段：`market_id`、`borrower`、`quote_block`、`head_block`、`market_params`（含 loan/collateral/oracle/irm/lltv 与 `loan_token_symbol`）、`route`、`repay_usd`、`route_depth_usd`、`est_profit_usd`、`loan_token_usd`、`seized_assets`。可附带 sender 的 `signal` 字段；其它报价元数据会原样保留。默认报价最多落后 head 2 块。抵押品 tier 为 mainstream 时 repay 上限 $500，其余按 $200；路由深度至少为 repay 的 2 倍。借款币只接受 USDC/WETH/EURC/cbBTC。

新机执行：

```sh
tools/base_liq/research/run_opportunity_generator.sh
```

输入默认位于 `~/base/c112/c112a/run_7d/out/positions_liq.jsonl` 和 `~/base/c112/route_quotes.jsonl`，输出 `~/base/c112/opportunities/templates.jsonl`。连接闸门由生成 route quote 的上游采集作业负责；该脚本本身保持无网络，因此不会额外建立外部连接。
