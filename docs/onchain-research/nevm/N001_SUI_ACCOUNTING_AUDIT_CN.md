[DONE] SUI 会计/归因小样本审计（不构成套利验收）

本审计只读取桌面稿、采集脚本与既有 gzip；不发 RPC。三笔均取自 checkpoint `331737320`，文件：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/raw_checkpoints/checkpoint_331737320.json.gz`。本次快照目录含 53 个 checkpoint、1997 条首屏交易，其中 13 个 `hasNextPage=true`；数据仍在增长。抽样原始响应未压缩 SHA256 `cf17262bbebcd9afe47b14461d664e6da6384458a79480b8e9c8d7549f28fceb`，gzip SHA256 `6afb5b330cd6fb3ebfcdc889107a76d76dad966fbf509899c1e286a0f8e25997`。

|digest（Suiscan）|sender|SUI balanceChanges amount（整数 MIST）|gasPrice/RGP|gasSummary comp+storage−rebate（MIST）|
|---|---|---:|---:|---:|
|[7HtUd4RreWC3mHyoroanRWgGATeY2cLJ8B2WPtenzAKJ](https://suiscan.xyz/mainnet/tx/7HtUd4RreWC3mHyoroanRWgGATeY2cLJ8B2WPtenzAKJ)|`0x0feb54a725aa357ff2f5bc6bb023c05b310285bd861275a30521f339a434ebb3`|−4,814,604|100/100|127,000+127,170,800−122,483,196=4,814,604|
|[3Cu3CK6aqHaU2Fbz4vbkv6UFrBme3UcoG88ePQxLBWLT](https://suiscan.xyz/mainnet/tx/3Cu3CK6aqHaU2Fbz4vbkv6UFrBme3UcoG88ePQxLBWLT)|`0x0feb54a725aa357ff2f5bc6bb023c05b310285bd861275a30521f339a434ebb3`|−1,874,280|100/100|124,000+76,463,600−74,713,320=1,874,280|
|[FJ3nFy6KrPDV6Yfxhw4CbwAzv1VAmFFUZgGoZXCUoUvZ](https://suiscan.xyz/mainnet/tx/FJ3nFy6KrPDV6Yfxhw4CbwAzv1VAmFFUZgGoZXCUoUvZ)|`0x3fc614bbd33a8c0f996f70db8c8c1e64d0ae3f6b36b31fb3f083d81c1f8228f5`|−447,688|100/100|175,000+27,268,800−26,996,112=447,688|

三笔是 DeepBook 订单操作/Bluefin Perp 订单操作样本，不能据此认定严格套利；严格 arb 验收样本不足，亦不能据此宣布无套利。balance changes 的原始键为 `address,coinType,amount`，脚本 `parse_tx`（148–157 行）却取 `owner.AddressOwner`，会漏掉 sender Δ。修复解析映射后以余额变化作为已实现净现金流；gas summary 仅作对账，不能再扣一次。失败交易成本按失败交易的已识别实际余额变化入账；外部赞助人付费须归到 gas payer 并有策略归属证据，否则成本归因 UNKNOWN。

`transactionJson.gasPayment.owner` 可见但当前输出未保留；需输出 payer、sender、status、完整逐 owner/coin Δ、gasSummary 分项、gasPrice、epoch RGP及缺失标记。样本扫描中 payer≠sender，故不可默认 sender 承担手续费。脚本以 RGP=100 兜底、零值 ratio=1（145–146 行），缺失值应为 UNKNOWN。`nonRefundableStorageFee` 已属于 storageCost 结构，不应额外重复计入上述净费公式。

GraphQL 查询请求 `transactions(first:50)` 并取 `pageInfo`（59–64 行），采集只遍历 `nodes`（297–301 行），未跟 `endCursor`；快照中 13/53 checkpoint 有后续页，至少有交易被截断，分母与覆盖率未知。必须续页并去重后才可报告覆盖率。单笔的 `balanceChangesJson`、`transactionJson` 是被请求的 JSON scalar，不是另一个分页连接；这不能弥补外层交易缺页，也不能证明每笔命令均为成交。

分类器把识别包任意 MoveCall 都计为 DEX call；订单管理不等于成交/套利。其 `custom_packages` 是未命中白名单的外部包，不代表自有程序。`0x3492…` 在映射中误标 `Turbos_Bluefin_Pool`；另有 Aftermath 包 `0xefe170…` 只在代码映射、未见桌面清单。需拆分公共协议、操作类型/成交事件、策略自有包控制权证据；未证实自有归属不得标记自有。桌面稿“均链上反编译验证”及通用主页链接不能证明各 64 位 ID；逐个精确官方代码/部署来源未核实者为 UNKNOWN。

SIP-45 有官方提案精确链接（https://github.com/sui-foundation/sips/blob/main/sips/sip-45.md），状态 Final；提案描述基于 gas price 的优先提交，但不单独证明样本 checkpoint 已启用的协议版本/机制，当前部署结论 UNKNOWN。桌面稿 DefiLlama `$1.54B` 与 SevenX 论断缺少可复核的具体数据/文章 URL，不能采信为量化证据。无合格套利样本时只能报观测合格笔数 0、观测毛利 0；总体净利及未识别成本 UNKNOWN，不生成收益结论。

官方依据：GraphQL 分页与 `endCursor` 用法 https://docs.sui.io/develop/accessing-data/graphql/query-with-graphql；GasCostSummary 字段 https://docs.sui.io/references/sui-api/sui-graphql/beta/reference/types/objects/gas-cost-summary；SIP-45 如上。抽查代码：`nevm_sui_collect.py` 查询 59–64、gas 138–146、余额解析 148–157、命令分类 164–182、首屏遍历 297–301 行。
