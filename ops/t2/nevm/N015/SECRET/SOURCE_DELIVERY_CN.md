# N015-SECRET：公开账本与隐私 AMM 证据边界

## 结果

在 2026-10-11T01:15:56.542339608Z（height 27556730）至 02:16:17.888654940Z（height 27557382）的 3,621 秒区间，官方 Secret 文档列出的免 key RPC 与 LCD 均可公开读取；RPC transaction search 对 query `tx.height>27556729 AND tx.height<27557383` 返回 39 笔，page=1/per_page=100，total_count=39，因此仅对该 endpoint/query 的分页完整。RPC 报告 `tx_index=on`，但全索引覆盖完整性 UNKNOWN。

39 笔均 code=0；有 15 笔多消息、19 个 `MsgExecuteContract` 消息分布在 9 笔交易中。19 个消息/9 笔交易是 Cosmos 合约调用计数，不能当作 19/9 笔 DEX 成交。原始执行事件公开了合约地址，但 Wasm attribute 键和值为不透明编码字节；未解密，也未使用 viewing key、permit、签名或私有查询。实际 DEX 交易数、资产/symbol、owner、swap payload、同 owner gross A 出入、dust、中间库存、净利均 UNKNOWN。严格循环已确认 0，可计算样本 0/39；这是字段不足造成的“未确认”，不代表链上或全网为零。

AuthInfo fee 汇总为 992,303 uscrt（样本内公共交易原始币额，不折美元）；显式 fee.payer 与 fee.granter 字段各 0/39。未推断默认 signer 的身份，也未把 fee payer 当作套利 owner。样本 code 失败数 0；actor 映射缺失，失败手续费归属 UNKNOWN。无 API key 或付款请求出现在本次 HTTP 探测中；一般设施收费政策与执行费用不可互推。没有 USD 估值或日化净利计算；没有把稳定币按 1 USD 估价。

## 三笔真实公开交易抽样（均有 MsgExecuteContract；不声称为已确认 DEX 成交）

| Hash | 高度 | 公开 RPC tx URL | 原始响应 SHA-256 |
|---|---:|---|---|
| `5671C4CF3EF4E1844D9AAD73736C577A7D0C36C3384F3757561E146098566FE0` | 27556748 | https://rpc.secret.mainnet.secret3.dev/tx?hash=0x5671C4CF3EF4E1844D9AAD73736C577A7D0C36C3384F3757561E146098566FE0&prove=false | `429a987e703c3c719d878226527bbfef3ecb7d7e027ec6a0822da8279ee1cbaa` |
| `119E5FC6A345E2D8B0BB75226EC7D108073D1953A47EB4E5840AE29EB6CF422A` | 27556768 | https://rpc.secret.mainnet.secret3.dev/tx?hash=0x119E5FC6A345E2D8B0BB75226EC7D108073D1953A47EB4E5840AE29EB6CF422A&prove=false | `2bdaf8c0a1f8a90ada938361901ff0a008b09756547a515a8050c7fd29b86930` |
| `90BAACD4DFB8ADB542D21D33374635573EBAC274B83612EE53A8D852CA10126E` | 27556887 | https://rpc.secret.mainnet.secret3.dev/tx?hash=0x90BAACD4DFB8ADB542D21D33374635573EBAC274B83612EE53A8D852CA10126E&prove=false | `beef65ba5a8bd7f0fca61ac9b42c4a165a032e7e94c8671d01796e8b9dca9cb3` |

## 官方机制线索（非本线执行证据）

[SecretSwap 文档](https://docs.secretswap.net/the-protocol/overview)描述其 Secret 合约 AMM 与加密输入；[ShadeSwap 文档](https://docs.shadeprotocol.io/shade-protocol/advanced-topics-apps/shadeswap)描述其隐私 AMM。两者只说明机制线索，不能证明采样交易属于对应 DEX、同一 owner 循环、交易资产或经济利润。

## 费用、覆盖、建议

RPC/LCD 请求是公开 GET；请求没有 API key 或付款。此事实不证明服务商长期免费或不限额。执行费用按链上 AuthInfo SCRT 原始单位单列，不推为零，也不折 USD。样本 3,621 秒；`total_count=39` 是该公开索引 query 的分页分母，返回 39/39；不是全链覆盖率。跨节点/索引遗漏率 UNKNOWN。没有真实套利 gross 值，故 `daily_net_profit` UNKNOWN（缺少可年化分子与机会覆盖率）。

建议档：WAIT_FOR_PUBLIC_EVIDENCE。候选、signer、top1/3–4 hop、净利、可达覆盖比均 UNKNOWN（全链/可达候选分母未证）；这不构成链不可交易或强制付费判断，也不进入“放弃”档。SecretSwap/Shade 不因名称、合约调用事件或 symbol 被认定为样本资产。

## 可复核产物

- 结构化原始字段/逐笔记录：[RESULT.json](RESULT.json)
- 研究候选行：[PROPOSED_ROW.json](PROPOSED_ROW.json)
- 外置缓存：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/SECRET/20261011T021416Z/`
- HTTP method/status/UTC/latency/bytes/SHA/raw path 记录于 `manifest.jsonl`。官方 RPC/LCD、区块、交易、search 和 GitHub 原始 bytes 均保留；RPC/LCD 文档 HTML 首次读取超时/404 的完整结果也保留为零字节 timeout body 与 404 response。缓存实测约 4.81 MB，限额 2 GiB。
- 实际命令：`python3 tools/onchain_research/n015_secret_probe.py`（9 次低频 GET，0.5 req/s 以下；RPC status height 27557375）；之后追加 frozen-hour query 和 3 次 tx_search、5 次 block 与 3 次单笔 tx GET，均间隔至少 2.1 秒。
- 实际分析命令：`python3 tools/onchain_research/n015_secret_analyze.py`；输出位于外置缓存 `analyze_stdout.json`。
- 实际完整性检查：`python3 tools/onchain_research/n015_secret_verify.py`；输出 `checks_passed=true`、manifest 21 条、分页 39/39、3 笔原始样本与搜索记录交叉核对通过、issues=[]、缓存 4,807,754 bytes。
- 预算中并未继续等待到 1 小时后的新增尾部；本交付的冻结区间本身为 3,621 秒（约 1 小时），截至 02:17Z 已结束收集。
