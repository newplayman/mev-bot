# N015 Polkadot Asset Hub：冻结缓存有限复核

## 范围与可复核输入

- 只读缓存：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/POLKADOT/20261010T235114Z`；占用 31 MB。未发起网络请求。
- 声明窗口高度 21677761–21678060；合并 JSON 有 300 条记录。原 HTTP 批次响应正文没有落盘，因此完整性、实际采样率和窗口墙钟跨度均为 `UNKNOWN`；12×300 秒只是理论换算，未由 Timestamp SCALE 值验证。
- HTTP 账本 34 条；20 组 batch 请求各有 status/latency/response bytes/SHA/UTC 元数据。账本 SHA256：`5c7463d091f2f7a6ad93cc2ed65d6429b5994ead910232afcb950640439caada`。
- Metadata 响应文件 1,278,574 bytes，文件 SHA256 `0ce6b8206f5867a3087c29f05d03779fe0e7c78af213f6f602b7962503a3181b`。此 SHA 证明缓存文件本身；没有批次原始 HTTP 正文可供独立重建校验。

## 三笔原始样本

| 高度-序号 | 缓存 block hash | Extrinsic bytes SHA256 | 浏览器链接 |
|---|---|---|---|
| 21677774-2 | `0xc2e15bbcb240bd8cb948b168276143e1c4cb8fab1fab2a6a5f4f5a55d867260d` | `ac314549de585de6d0f2ef82cc4cbf5f3d445cc142c17df714aebf752b674871` | [Subscan](https://assethub-polkadot.subscan.io/extrinsic/21677774-2) |
| 21677845-2 | `0x0b21dd5b6000e8a9c1a27bf62d5363dbc464262ffe869c196c17447f944f9dd3` | `8483d711c8f42c5b30fbdb571811c058dbce67605fa14df6b7ef70808cd3d6ec` | [Subscan](https://assethub-polkadot.subscan.io/extrinsic/21677845-2) |
| 21677972-2 | `0xbdad0b54aed9a1d7c4acf4c4fc741120e65335711620fd024cee45f986f0dabd` | `4f55364fc0c4f56a5ae339741edf9ba45be381f8e620c2facf9a02dca25ff3d6` | [Subscan](https://assethub-polkadot.subscan.io/extrinsic/21677972-2) |

本地对上述三个缓存 extrinsic 重算 SHA 与表中值相符。链接是定位链接，不代表本轮访问或链上独立核验。缓存数据没有已解码的 signer、MultiAddress、MultiSignature、signed extensions 或 call，因此 signer、call、结果事件及 payer fee 都是 `UNKNOWN`。没有证明 DEX 成交、gross 资产 A 流入/流出、中间资产 dust、tip 或失败费用。

## 结论边界

严格闭环数、候选数、成功/失败数和 DEX 数均为 `UNKNOWN`，不得写成 0。覆盖比分母未证且可能为零，标记 `DEGENERATE` 并排除总判。资产 ID/decimals、native/foreign 资产映射、价格折算、净利润、日化与三档建议均为 `UNKNOWN`。不存在足够证据建议推进、待命或放弃。结论为负是可接受、甚至预期的结果；本交付不粉饰空证据。

先前 RESULT/DELIVERY 中的 8 signer、0 DEX、0 strict cycle、0 tip、100% 普查、3600 秒实测及分类结论现已撤销。旧 strict-gate 测试中的正向样例是合成输入，不是链上交易证据。

## 实际命令

- `python3 tools/onchain_research/n015_polkadot_cache_audit.py` → `{"result": "ops/t2/nevm/N015/POLKADOT/RESULT.json", "samples_verified": 3, "window_records": 300, "http_ledger_entries": 34, "strict_cycles": "UNKNOWN", "window_completeness": "UNKNOWN"}`。
- `python3 -m unittest tools.onchain_research.test_n015_polkadot_strict_gate -v` → 8 tests passed；仅验证旧 helper 的合成判据与结构计数，不验证真实 SCALE 解码或原始窗口完整性。
