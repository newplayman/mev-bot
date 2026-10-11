# G-A1 Base 历史状态 pilot

此工具核验 Morpho GraphQL 原始 body SHA 与事件页 pointer，并从 2026-10-08 15:00–18:00 UTC 的 1,369 条 Base 清算事件按六个时间层、每层五个还款 raw 金额分位目标抽取 30 条，优先覆盖不同市场。不同资产的 raw 金额不等同于经济金额分层，输出明确标记 `amount_strata_are_economic=false`。

key2 continuation 仅从 shell source `~/.config/mev-research/alchemy_rh_key2.env` 后运行；endpoint 依据 `GA_RPC_NETWORK=base|eth`、`GA_RPC_PROVIDER=alchemy|custom` 与 `STATE_RPC_URL` 末段在进程内重建，自定义 provider 从 `GA_RPC_ENDPOINT` 取值。此轮 Base Alchemy 的持久元数据只记录 `https://base-mainnet.g.alchemy.com/v2/***`。不允许 endpoint fallback；HTTP 429 或 JSON-RPC rate limit 全任务停止。先用 `--smoke-only` 取得实际 gate，再运行完整 30x3。

key2 Base+ETH 共享 CU 硬上限 800,000，`eth_call=26`、`eth_getLogs=75`、`eth_getBlockByNumber=16`；其余允许的身份/代码/receipt 请求按每次 1,000 CU 保守预扣。共享 journal 加锁、先 fsync 预扣再 dispatch；失败与崩溃预扣保留。全局最多 5 req/s，`eth_getLogs` 范围最多 10 blocks。请求账本记录 request/response ID、参数、原始 body base64+SHA、状态与时间；若响应 body 出现 key，拒存原文并以 `response_body_redacted_unverifiable` 标识后立即停止。

闸门成功时，30 个事件分别读取 block+1/+2/+3 的真实 market、position、params、oracle、IRM 与 block timestamp，按 WAD/Taylor 和虚拟份额整数计算借款 assets/HF，并按 Morpho 日志 txIndex/logIndex 回放本 borrower shares。可达清算上界、真实 captured 份额、历史路线报价及净额无证据时仍为 UNKNOWN；当前 GraphQL 价格不代替历史 oracle。

若 endpoint 拒绝历史状态，结果标为 `BLOCKED_HISTORY`：这证明端点访问受阻，不等于 archive 不支持。`--no-rpc` 离线输出将 chainId 与 code 明确标为 UNKNOWN。

父级此前 public endpoint 共计 53 次并在 HTTP429 停止；该事实与 key2 独立 CU journal 分账。key2 continuation 的实际输出写入外置盘 `gen/ga1_base_wave/key2-continuation/out`，不覆盖原始输入或父级输出。

二级key2有界收口：source c2a1b942，17tests通过；790原请求/响应SHA与真实ID通过，五输出SHA核过。共享791预扣/34391CU，余765609；第87笔block16CU无配对响应仍保留扣账。reservation的ga1-key2-*与ledger的ga1-r1-*不一致，按方法+时间逐笔配对790，不宣称ID绑定通过。原90δ输出450处record_seq不绑定对应原请求，已全部按真实method/params/raw重新绑定并独立整数复算，见key2-continuation/parent-artifact-review/integer_recheck_90.json。90区块末状态为27借款清零+63HF≥1、0仍不健康；仅该30样本的状态观察，非我方赢率/整波证伪。同块与后来份额派生字段受跨块日志排序未含blockNumber/单logIndex查找影响，pre_event_borrow_shares/other_liquidated_shares_after_event/other_bad_debt_shares_after_event/debt_share_ceiling全部排除。collector作为有界诊断源保留，不认可为已验可复用采集器；新阶段须独立原件绑定。route/quoter/net与三波闸门UNKNOWN；不第三返修审。
