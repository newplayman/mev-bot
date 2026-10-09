[DONE] T-004-R016-VERIFY
已对 10 笔不同 Base 清算交易做链上抽核，合计 12 条 API 事件全部与 Morpho `Liquidate` receipt log 匹配。
R015 两笔收据离线复用；另 8 笔通过 RpcPool 读取，未使用 Alchemy。
本次读取窗口共享 ledger 记录 20 个 unique begin、2 个 endpoint error；最终样本失败 0。
采集时价仅用于离线重估；历史净利、滑点和可执行价格仍未知。

样本固定方法：将 R015 已有的两笔独立 tx 纳入，再按 2026-07 至 2026-10 四个自然月，以时间/hash稳定排序，在每月约 1/3 与 2/3 位置抽取交易；重复项由全窗固定排序候补补齐。样本有 10 个 distinct tx、12 个事件行；该样本用于核验字段和费用口径，不代表全量的随机概率样本。

实际链上核对通过的字段为 `txHash`、`blockNumber`、`logIndex`、`marketId`、`borrower`、`caller/liquidator`、`repaidAssets`、`repaidShares`、`seizedAssets`、`badDebtAssets` 和 `badDebtShares`。按 API `(txHash,logIndex)` join 后 12/12 全字段相符。R015 原始收据分别来自 `/T-004/raw/receipt_214dee8e…baddccd1.json` 与 `/T-004/R015/new_liquidation/receipt.json`，没有重复拉取。

RpcPool 首次读取真实 `eth_blockNumber`：provider `base_public`，request ID `2dc6d363d9954a2fb9d1ea81b54a3c0b`，返回 head `0x31eebaa`。8 笔新收据最终均由公共 provider `base_tenderly` 成功返回；Alchemy 调用数为 0。各收据请求 ID 如下：

| Tx（前缀） | 收据 request ID |
|---|---|
| `0x7f9c6bca` | `6b325be0caa449b2929ef082d30fbae3` |
| `0xb0306c2f` | `bf645305231b497a9ca91815d45ebc17` |
| `0x7e168a20` | `788412aff86c4e10860663bbc3f63648` |
| `0xb1d0842c` | `cb94687ff62646f09c34da521854446b` |
| `0x5b67f393` | `fbc77cd450234d6d97584694313df68d` |
| `0x4b3ef933` | `0d8547c87bd04a9b8a5d94c8bc9cda85` |
| `0x8524737c` | `bb01fa26c0c644c5b32c2b366d84477e` |
| `0xa3943055` | `fe07c3998d794ff1926d4e02d376f0e4` |

核对期间共享 ledger 的 20 个 begin 包括真实 head、endpoint chainId/health/fallback 与收据读取；ledger 共增加 40 行 begin/outcome。两个 endpoint error 均已由后续 provider 成功恢复：`base_publicnode / eth_getTransactionReceipt` request `9c0943b5925d4779aef88d568b6f0be9`，`base_developer_access / eth_blockNumber` request `af15476a5f0842b39e07551b4f19192c`。没有终态 receipt 失败。并发采集窗口统计来自共享 ledger，故 20 begin 是保守窗口总数，不声称全部由本脚本独占。

10 张收据均含 `gasUsed`、`effectiveGasPrice` 和 `l1Fee`。L2 fee 按 `gasUsed × effectiveGasPrice` 计算，L1 fee 仅加一次；费用为交易级，不分摊到同一交易的多个借款人事件。USD 显示使用异步当前 WETH 估价，仅作费用尺度 proxy。原始 receipt、逐 tx meta 和运行 checkpoint 在外盘 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/chain_verify/{raw,meta}/`，分析数据在 `.../R016/analysis/r016_analysis.json`。

复现命令：`python3 tools/t004_r016_verify_sample.py` 为本次真实只读采集；`python3 tools/t004_r016_analysis.py` 只离线读取 API 页、价格快照及已保存 receipt。后者输出：`coverage=3224 rows / 1841 tx; selected=10 tx / 12 event rows; reused_receipts=2; chain_receipts_present=10; verified_events=12; prices_loaded=49`。完整 begin/error 计数见外盘 `chain_verify/meta/verification_run.json` 与共享 ledger；无签名、无交易。
