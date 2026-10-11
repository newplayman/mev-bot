# NG1/HIGH_T098 交付

- Source commit：`7852f2680227de21f7f57fdd521ca35df54b3a0a`；NF frozen raw source commit：`8cd42cc57c12fd3f423a554a70f18915993cac53`。主线 audit 仅读取，未改写。
- 新 raw/data：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng1/20261011T101816Z/high_t098/`，11,326,230 bytes；主要GraphQL批次60/60成功，单批≤10、0.15 rps、最大响应424,176 bytes、0个429；GitHub官方source tree/blob另2响应。另有3个GraphQL抽核/字段查询（其中1个无效字段请求错误已保留；schema查询后签名查询成功）。raw全部低于8MiB，目录低于1GiB。
- 可复核请求响应：seq1 `25046cdf6e3d9995fd0e437939d0915a11d06a315f0ac79635654f3483a031f9`；seq30 `1053c36733d23a866bdc0100e2e9c44082358832f3b97bb4f7383cd35b43a7f1`（请求含10 digest effects + balanceChangesJson）；seq60 `49b95e0ac76515d618d92c215dbadbb01238d401359dfe613c94eadc70be6ad6`。每份 request SHA 与全部 response SHA 见 `capture_manifest.jsonl`；GitHub source request/response见 `source_manifest.jsonl`。
- 覆盖：366 event、320 unique tx；gasSummary 320/320、effects SUCCESS 320/320、balanceChanges 320/320。派生CSV：逐笔366、日30、PTB/gas 320、事件币种对账366、地址balanceChanges 734、bucket 4。此前 medium seq11/12碰撞记录未改写，旧audit指明排除并使用seq41/42替代。
- 三笔独立raw抽核：seq65对8HpU…7PB3、CRbf…wtSc、AFrf…XVZD分别返回同一交易sender及1个Ed25519 signature；seq44对账显示事件bonus分别与sender同币delta不相等，AFrf的SUI另一地址变化 `+21,812,384,711`。amount、sender与响应SHA见 `REPORT-T098.md` 和 `independent_sample_manifest.jsonl`。
- 经济：名义 bonus `$12,066.7484`；删最大3个unique tx后毛额 `$3,254.0236`/30日。320 tx gas `$314.5307`。bonus减gas敏感性 `$2,975.0641`、`$99.1688/日`；5%/10%分别 `$4.9584/$9.9169/日`，距目标 `$50` 差 `$45.0416/$40.0831`。完整净收益判据仍 UNKNOWN。
- 官方 GitHub 同一 devel tree 内 `lending_market.move` blob 与seq43 SHA一致；`reserve.move` 证明先取协议费、liquidator bonus取剩余，故事件 `liquidator_bonus_amount` 是协议费扣除后的部分。事件schema不含受益地址。366个事件币种对账：bonus=same-sender delta 1、不同174、delta未知191；余额行180/734地址既非事件/交易sender也非gasOwner，实际控制人无法推定。
- 仍缺：179/320发现flash/repay命令但flash费用未知；余额变化6行缺币价；换汇滑点、真实owner/bot-router身份、历史首次可清算时间、事件窗口外失败尝试未知。gas为Sui `computation+storage-rebate`，不重复加nonRefundable fee；负gas cost不钳零。`>=100 USD` 桶 n=14，DEGENERATE，排除总判。
- 实测测试：`python3 -m py_compile tools/onchain_research/ng1_suilend_economic.py tools/onchain_research/ng1_fetch_complete.py tools/onchain_research/test_ng1_suilend_economic.py`；`python3 tools/onchain_research/test_ng1_suilend_economic.py` → Ran 10 tests, OK。
- 完整字段与missing vector见同目录 `RESULT.json`；研究说明见 [NG1 Sui liquidation economics](../../../../docs/onchain-research/nevm/NG1_SUI_LIQ_ECON_CN.md)。
- 执行异常：一次重算 stdout 被误导向 `/tmp/ng1-high-summary`（5,178 bytes，Mac主卷）。由于删除硬线，本线未删除该文件；需要删除时须先获授权。
