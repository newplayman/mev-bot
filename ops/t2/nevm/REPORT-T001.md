[DONE] N-001 六链桌面核验完成；N-002逐链接续采集，收益归因仍进行中。
UTC：2026-10-09 16:17:58Z–17:14Z，≤1h；最新裁决 INBOX N-004。
交付：docs/onchain-research/nevm/N001_DESK_CN.md（六链分节，原始探针/来源/未知项与后续）；主线35fd69b9。
原始数据：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/{sol,sui,xrpl,strk,xlm,sei}/。
SOL：官方getBlock v1历史24.4h HTTP200/2231ms；共享4s；计划600slot；N004版本快照见REPORT-T004。
SUI：旧JSON-RPC -32601；GraphQL历史24h HTTP200/1355ms；2500checkpoint完整分页raw；共享2.1s。
XRPL：s2.ripple.com expanded ledger可回24h；实际close_time冻结107520192..107542549、1200随机PSU；共享2s。
STRK：修正2.5rps违规，旧研究PID9589已TERM确认退出；现在共享2.15s、监督deadline20:56:02Z/1900MB。
XLM：LOBSTR历史≥24h HTTP200/2568ms；冻结24随机分层ledger；完整tx(include_failed)/payments采集标记17:00:04Z。
SEI：chainId1329；只增免费rpc配置，检测器原SHA419e1eaa…不改；6h指定窗口236591359..236638834；共享≤.5rps。
DEX/排序：专项每项附官方入口/代码与探针；无法证明精确package/contract/激活的项为UNKNOWN，不以homepage替证据。
实际二级命令复跑（定向，不全量）：
SOL test_02_integer_raw_token_amounts_and_no_double_fee_subtraction / test_07_real_gzipped_block_read：2 OK；N004另2 OK。
SUI test_real_checkpoint_fixture_sender_sui_deltas / test_graphql_address_missing_costs_and_sponsored_payer：2 OK。
XRPL test_01_frozen_window_timestamp_validation / test_02_resume_and_deduplication：2 OK。
STRK test_04_ekubo_single_event_not_double_counted / test_unknown_contract_selector_and_missing_fee_are_not_proof：2 OK。
XLM test_credit_same_code_different_issuer_are_not_equal / test_small_stroop_amounts：pytest 2 passed。
SEI test_evm_arb_census_detector_sha_unchanged / test_rpc_pools_sei_endpoints_rate_limit_and_tiers：2 PASS。
来源/主线验收SHA：SOL dcdac6ef→59a87b66；SUI luna修复2aa8f619 scoped→9f3b63a1；XRPL c00e071a→4b347995。
STRK 两次agy会计QA失败后luna795b8b7a→e33edc0e；XLM98e92582 scoped→52bf624e；SEId6422719→15f0ad76。
金额防伪造：SOL/SUI/XRPL/XLM分别见N001_*_ACCOUNTING_AUDIT_CN.md，普通/候选抽查不能代替3笔合格套利。
STRK二级重读3raw回执匹配缓存sender/FRI fee及gzip SHA d7037a69/e7c2c785/bd46da2b（完整记录外置EXECUTOR_ACCOUNTING_AUDIT_CN.md）。
SEI前期一笔候选非严格套利；最终≥3笔合格抽查待receipts落盘，不伪造满足防伪造条件。
XLM二级原始分页核验：24/24 tx和pay末页<200、前页均200，6375tx/4805payments，与完成标记一致；会计初审误分类已退回纠正。
N-002各deadline不重置；当前SOL/SUI/STRK运行旧parser，最终用修正口径对冻结计划内关闭raw重放，运行extract不作权威净利。
覆盖、费用主体、所有资产闭环、自有程序、>=2DEX执行、窗口价格、失败费/小费与PSU bootstrap仍需最终验收。
严格合格、净利/CI/集中度暂UNKNOWN；不能把candidate、调用数或成功balance净额当完整收益。
未触碰生产/RH/Ohio/签名/发送/钱包/注册/付费；未删除文件，修订旧数据保留作追溯。
N-003尚未完成，G1–G4由一级裁决；字段缺失不判经济路线关闭。
