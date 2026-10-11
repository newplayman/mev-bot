# N015-NULS 有限交付

## 范围与身份

- 目标为 NULS 主网原生多资产与合约 VM 执行证据。官方文档标明 MainNet `chainId=1`、原生 NULS `assetId=1`；资产主键使用 `(chainId, assetId)`，symbol 仅作标签。
- 官方接口文档列出 `api.nuls.io`、`public1.nuls.io`、`v1.api.nuls.io`。官方 REST 文档还分别描述普通交易 coin from/to、合约交易类型及合约执行结果接口；这只证明接口规格，不证明当前公开历史可用。
- NULS 与 Nerve 异步跨链数据严格隔离；本次未混入 Nerve/其他链行情或成交。

## 实测与账本

- 采集脚本：`tools/onchain_research/n015_nuls_probe.py`。只向官方列出的三个域名发送 6 个 GET（`/api/info` 与 `/api/block/header/newest`），请求间隔至少 2.1 秒，单请求超时 8 秒；没有 key、注册、付费、签名或写请求。
- 时间：2026-10-11 01:57:58Z 至 01:58:19Z。6 个完整响应/错误字节均保存并记录 UTC、method、status、latency、byte 数、SHA256；明细见外置缓存 `.../20261011T002305Z/manifest.json`。
- `api.nuls.io`：一个 TLS 握手超时；另一个 HTTP 200 但为 1265 字节 HTML，而非 JSON。`public1.nuls.io` 与 `v1.api.nuls.io` 的两个路径均 TLS EOF。结构化 JSON API 成功数 0/6。
- 无区块高度、区块头、交易、coinFrom/coinTo 或合约执行结果可用。因此没有实际冻结的一小时区块窗、分页覆盖或概率采样率；上述数值为 UNKNOWN，不能把 0 个已取得样本推成网络全网 0。
- 实际交易样本 0；真实 DEX 成交 0；严格循环候选 0。gross 付出/回收、同 owner 与同资产、至少两笔 DEX 成交、中间库存 dust 均无证。分母 `n=0` 标记 `DEGENERATE` 并排除总判。
- raw coin conservation、fee/gas/退款/失败费及 payer-owner 归属、USD 毛利和年化均 UNKNOWN。无价格源 UTC，不假设 stablecoin=1 USD；免费接口不等于零执行成本。
- 候选、签名者、top1、3–4 跳、净利、可达覆盖比、推进/待命/放弃档位均 UNKNOWN。结论为负是可接受、甚至预期的结果；本次是数据可得性失败，不构成“无机会”或全网零的结论。

## 来源、命令与产物

- 官方来源：<https://docs.nuls.io/chain-api/i_rpc_protocol.html>、<https://docs.nuls.io/chain-api/sdkProvider.html>、<https://docs.nuls.io/zh/chain-api/i_nuls-api_RESTFUL.html>、<https://nuls.io/>。
- 实际探测命令：`python3 tools/onchain_research/n015_nuls_probe.py`；输出记录于本会话/终端，缓存 manifest 含逐请求状态和 SHA。
- 结构校验命令：`python3 -m json.tool ops/t2/nevm/N015/NULS/RESULT.json`。
- 结构化结果：`RESULT.json`；建议汇总行：`PROPOSED_ROW.json`；原始字节外置缓存，不超过 2GB。
