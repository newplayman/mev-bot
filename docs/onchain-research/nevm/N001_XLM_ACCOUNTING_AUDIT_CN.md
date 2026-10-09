[DONE] XLM 会计/归因小样本审计（不构成套利验收）

只读检查桌面稿、`nevm_xlm_collect.py` 与外置盘数据；未调用 Horizon。候选文件快照 SHA256 `954a2cce6a71e792ac8ca8f85744e80358b3c43c525eb4686d0775289edb51d0`：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/raw/candidate_arb_transactions_raw.jsonl.gz`；支付文件快照 SHA256 `7052f9ea1fba5047271be0d2a225d6f73ab71137bf8712b9138b06354a48a620`：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/raw/sampled_payments_raw.jsonl.gz`。文件在采集期间变化且 gzip 均缺 trailer；以下为各自读取时可解码前缀，不视为完整数据集。

|tx hash / 浏览器|ledger / operation|from=to|type/code/issuer（源→目标）|amount（decimal；差额 stroops）|fee_charged（stroops）|
|---|---|---|---|---:|---:|
|[848aa6f0…4502a6](https://stellar.expert/explorer/public/tx/848aa6f0e3860d18aa3e24a6e9974627571e56e4417e72102cb4512e3f4502a6)|64839380 / 278483016592932865|`GCO45COWIBDZEGJ3DRGDGCCCJXK777F2S6D6HXQKXVB3EKQVCQU7B2WA`|native/— → native/—|0.0123615→0.0124191；+576 XLM|100；payer `GD2ODX5V7OHB5EIKOJ3SQGOS4VECZYZ7VJVO23APQ4M3FZ2BZLBDUXO5`|
|[849d4132…9853af](https://stellar.expert/explorer/public/tx/849d4132dc9d5b17dd105191f6b8e5884e265a9d5a4d22b6b977ded5c19853af)|64839380 / 278483016592982017|`GCO45COWIBDZEGJ3DRGDGCCCJXK777F2S6D6HXQKXVB3EKQVCQU7B2WA`|native/— → native/—|0.0025021→0.0025719；+698 XLM|100；payer `GBLJDF6IMDMPVIONK3G4TG3BCZD7E46JQY7LANQATUWMUAORYHUZKI65`|
|[78f9b5d8…00fa3a](https://stellar.expert/explorer/public/tx/78f9b5d8b85696c818fca6c0b191873204faf62931e43d7df7440fc72600fa3a)|64839380 / 278483016593104897|`GD77RS525TLPXBSFTZSHDEVDSCDO3NQBTATLRJQVHBOTKUC2PMGPTQEF`|credit_alphanum4/SHX/`GDSTRSHXHGJ7ZIVRBXEYE5Q74XUVCUSEKEBR7UCHEUUEK72N7I7KJ6JH` → 同资产|1.8467282→1.8502433；+35,151 SHX|200 XLM stroops；payer=from，source account 不同|

三笔均被标 `is_profitable_nominal`、交易成功且为真实 path-payment 候选；严格套利验收笔数为 0，证据不足以验收三笔完整套利。前两笔是 sponsored fee；第三笔收益资产为 SHX、手续费为 XLM，不能跨币种直接净额相减。候选公式按 `source_asset_code or source_asset_type` 比较、忽略 issuer（脚本 167–175 行）；不同 issuer 同 code 会误判同资产。应比较完整 `(asset_type, asset_code, asset_issuer)`，native 用类型判等；保留输入/输出原始 Decimal 和整数 1e-7 单位。`from==to` 只证明该 path-payment 的账户字段相同，不证明整笔交易所有资产净额闭环；检查同交易其他操作、账户/fee payer、其他资产变化。费由外部 payer 承担时，策略成本归属须有控制关系证据；fee 若已纳入策略账户同资产余额 Δ 不得再扣。只有有完整路径、资产、成功回执和成本归属后才计套利。

采样结论不可用于总体收益或 CI：脚本用估算 17,280 ledger 定窗（93–105 行），而非从 UTC 边界 ledger 实测；以 `cursor=(ledger<<32)` 请求 `/payments`、每点限 50、不续 `next`（146–159 行），得到的是所选 ledger 游标之后的支付前缀，不是均匀抽取全体 ledger 内操作。脚本未把结果限定在被抽 ledger/UTC 窗口，也未对跨窗口游标或重复 tx 去重；当前 payments 前缀 669 条、ledger 64838501–64843203、时间 2026-10-08 16:51:27Z 至 23:23:17Z，和 24h 目标范围不一致。快照概率、纳入概率与分母不可识别，bootstrap CI 不可估；先固定真实 UTC/ledger 边界、逐账本随机化、完整分页、排除窗口外记录并记录每条 inclusion probability。

`/payments` 查询不带 `include_failed=true`；只对其返回的候选取 `/transactions/{hash}`（148–223 行），所以 `failed_tx_in_candidates=0` 不代表失败成本为零。官方 Horizon 支持支付/操作列表 `include_failed` 参数；应独立采全窗口交易/失败操作及 result/meta XDR、成功标记、`fee_charged`、fee_account，并按策略归属汇总实际失败费。候选缺失 gas/余额变化/其他操作证据，`from==to` 无法确认全交易净闭环；Soroban invoke 或 Horizon effects 单靠调用痕迹也不能证实至少两次 DEX 成交，需交易操作、事件/effects、合约身份及资产净变化证据。

桌面稿将 TLS EOF 归因为“GFW 对 SNI 干扰”（第17–18行），无握手/证书/DNS/跨端点对照，因果未证；改为“本地请求 TLS/EOF，原因 UNKNOWN”。“XOR 排序使同账本抢跑/尾随/夹击不可能”（第64–70行）超出排序证据可支持范围；改为“不应假设可由出价控制确定执行顺序”，不能推出 MEV 不可能。完成摘要称48采样点/失败候选0，但其生成文件快照可解码不完整；当前快照候选前缀有41条 nominal、支付前缀669条，不能以摘要数字或零失败作结论。官方参数依据：https://developers.stellar.org/docs/data/apis/horizon/api-reference/retrieve-a-ledgers-payments （含 `include_failed`）；代码行号以 `nevm_xlm_collect.py` 为准。
