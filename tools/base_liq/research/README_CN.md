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

`opportunity_generator.py` 是离线文件处理器：读取 7d observer 的 `positions_liq.jsonl`、G2 路由报价 JSONL 与新机生成的 `collateral_registry.json`，按市场及可选 borrower 连接，输出 S0/S1 adapter 的 shadow 机会模板。市场级 1-token 参考报价不代表候选实际深度，缺少候选特定经济字段时模板强制 `s1_eligible=false`；S0 输入仍需 feed adapter 补齐目标 flashblock 与预取的交易信封字段。机会模板器本身不访问 RPC/WS、不签名、不广播，也不读取 key。

注册表初版由 `route_quote_producer.py` 扫描新机 `~/base/c112/run_7d/runtime` 的全市场运行态，再按链上 `symbol()` 过滤 USDC/WETH/EURC/cbBTC 借款币；不从 `positions_liq.jsonl` 的坏账事件反推市场。每个保留市场默认 `review_status=pending`、`s0_shadow_allowed=true`、`s1_eligible=false`，所有抵押品安全属性为 null。S0 可消费 shadow 模板；S1 只有逐市场补齐已核验参数、硬过滤证据、tier、预言机类型，并经人工审核显式设 `approved` + `s1_eligible=true` 后才会开放。

报价器默认每个抵押品以 1 个完整 token 作参考输入量，允许市场行填 `quote_amount_raw` 覆盖；报价包含 `amount_in_raw`、各路线报价、最佳路线、逐跳 `min_out`、block 和时间。该参考尺寸用于 S0 路由模板，不代表当前仓位的实际清算尺寸或可用深度。只有带候选特定 repay、深度、利润和 USD 价格的精确报价行才能设 S1 eligible。借款币只接受 USDC/WETH/EURC/cbBTC。

新机启动周期刷新（默认每 30 分钟一轮）：

```sh
tools/base_liq/research/run_route_quote_producer.sh
```

脚本读取 `C112_PUBLIC_RPC_URL` 环境变量中的单一 HTTPS 公共 RPC，只读 `eth_call`、`eth_getCode`、`eth_chainId` 与 `eth_blockNumber`。请求串行、最多 3 rps；任何 HTTP 4xx/429 都立即停止，不重试、不切端点。Uni V3、Slipstream、Aero V2 地址及枚举参数沿用已复核的 C112c2r2 route set。默认写 `~/base/c112/opportunities/collateral_registry.json` 和 `~/base/c112/route_quotes.jsonl`。本机代码工作树不能访问新机 runtime 时，c2 在新机运行该脚本生成全量白名单注册表和报价。

机会模板整理命令：

```sh
tools/base_liq/research/run_opportunity_generator.sh
```
