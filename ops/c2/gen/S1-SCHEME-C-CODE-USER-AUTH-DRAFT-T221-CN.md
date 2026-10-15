# S1方案C写码授权原文草案（T221，交一级审）

状态：DRAFT。以下引文只有用户本人在 t2-c112 贴出后才生效；本文件及二级转述不构成 t2 写码或真钱动作授权。方案C设计范围已获用户批准，发送端尚未获本轮 t2 写码原话。

> 我本人授权 t2-c112 按 T220 已批准的 Base 方案C范围，只写发送端代码与离线测试，不签名、不广播、不加载钱包私钥、不启用LIVE、不启动任何生产进程、不做链上请求或付费试跑。代码由 codex luna high 完成。本次不是真钱运行授权；既有LIVE信封不因本次写码自动启用。
>
> 基线：commit ff7810b5e6a0bdf53da1e3d3138e9e97d298c114 的 tools/base_liq/sender/sender.py，SHA256 caebbbf174bd59785feeedc31e69f8032f855dc23f2e1daa29df8f73010fef63；先核基线，不以主工作树旧文件替代。实现依据 ops/c2/gen/SCHEME-C-DESIGN-T220-CN.md，SHA256 33f0b305ab62e2394a4a6c4170b0c4ad7241a4d1aeda40647ccdf7ebd8ddf83c。使用独立工作区与新产物路径，保留旧文件；禁止删除、自动清理临时目录、覆盖重建或改他人分支。
>
> 仅改 sender.py 的候选证据解码、既有健康块header复用/候选独立header核对、最终原子证据和dry/send共用签前闸；必要时允许 observer_fresh_gate.py 的纯验证逻辑及显式指定的离线测试。合约、路由、calldata、nonce、钱包、费用/预算账本、S0、observer生产配置及其余模块不在范围内。若实际需要超范围，停在具体diff与证据处报一级。
>
> 区分 B=本候选的observer证据块、H=既有健康状态块、C=observer游标、N=最终原子读取块。候选必须携带经审定的 scheme_c_v1 证据：B、日志block_hash、tx_hash/log_index、与候选一致的market_id/borrower、实际来源source_family、acquired_at_utc、canonical=UNVERIFIED。只能用同块、同市场、同borrower的真实日志；不能拿历史 first_liq_block_B0 当当前B，不能借其它仓位日志、伪造hash或新鲜度。无日志/oracle-only/旧schema/缺字段/未知来源均按现有UNKNOWN停止语义拒签，不能走跳过核对的旧路径。observer证据schema冻结前可做接口/测试草稿，正式联调须核 c2-gen 已审定的新schema和源SHA；若实际S0仍未传递证据，明确报输入阻断，本授权不准顺改S0或造可发送候选。
>
> 先取得并验证既有 health_header(H)，仅在 B==H 且该header来源可审计、与observer实际来源不同provider family、number/hash/parent及新鲜度全有效时复用，新增HTTP=0；否则对B只加一次固定独立公共provider的header读取，新增HTTP=1。显式 User-Agent: Mozilla/5.0，原共享暂停、每秒≤1次、小时2400及原账本计数不变。禁止同族dRPC/付费key回退，不把不同IP当独立来源证明；未知、403、429、暂停或预算不足均按原闸拒绝，不绕闸重试。
>
> 最终MC3仍一次外层eth_call，原五槽N/timestamp/baseFee/blockhash(H)/GPO索引不变；B==H追加blockhash(B-1)共6槽，否则追加blockhash(B)与blockhash(B-1)共7槽。严格ABI解码、规范重编码、成功位、32字节、getCode及runtime codehash原校验全保留。要求 independent_header(B).hash == observer.logHash(B) == 同一次MC3@N的blockhash(B)，且header(B).parentHash == 同次MC3的blockhash(B-1)。header.number必须等于B，hash和parent均为非零32字节。
>
> 原0<N-H≤3、0≤N-C≤3不变，候选要求0<N-B≤3（N==B拒）；header/state/墙钟与单调时钟RTT≤6秒、heartbeat≤30秒、原deadline、签前STOP、身份/codehash/GPO、F-R1/F-R2、链上minProfit、出价及所有费用/日月帽均不放宽。新证据验证放在dry/send共用路径、dry返回与签名前，不只在dry或只在send检查；最终签前STOP与deadline复检保留。不把单候选核验结果写回历史全局VERIFIED。
>
> 离线测试必须实际调用本轮源码，网络/密钥/签名/广播均用禁止副作用的stub；不跑全库discovery。覆盖：错误hash/parent、同源与来源未知、缺字段/旧schema、其它仓位借壳、无日志/oracle-only、B/H相同与不同、0/1/3/4块差、6秒/30秒边界、STOP、6/7槽与5/错误槽数、dry/send同闸。记录实际HTTP数量与MC3外层/子调用数量，固定输入可翻转断言；不将mock称真实预飞。
>
> 交付新commit、完整文件SHA、限定diff、指定测试命令和原始输出、未决输入/预算/时序问题。之后由非作者 agy high 按B类复核（最多两轮）；真机完整只读演练另行按一级审定脚本执行，公共读真实、付费/签名/广播为stub。全部过后才出新试跑审阅包报一级请我批准；本次不批准任何运行或付费试跑。

## 一级审阅提示

15:22Z只读盘点：S0 candidates.jsonl为0字节；watchlist 32、pricer 92、positions 100条有界尾样本均无block_hash，events 100条有hash而无market/borrower。当前端到端可发送候选覆盖UNKNOWN。gen只增证据并不等于S0已传递；相关适配不得默默扩大本次范围。

本草案尚未钉新实现SHA；基线/设计SHA已钉，候选schema及observer新SHA须实现复核后对接。一级可先审核写码范围，再由用户本人决定是否贴到t2-c112。原3/6/30与日月帽及停止语义不变。

身份字段补充：Borrow/WithdrawCollateral的onBehalf在topics[2]，其余Repay/SupplyCollateral/Liquidate在topics[3]。新增候选证据必须按官方ABI核主体，不复用旧gen统一topic3推断；该补充不授权修改S0或旧observer位置跟踪逻辑。源码取证见候选盘点追加节。
