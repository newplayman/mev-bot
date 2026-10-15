> **SUPERSEDED — 2026-10-15T16:37Z 一级裁决：T226 A 作废，不报用户、不实施。先完成 10/08 前100笔 v1/预言机日志召回测试，替代范围另行报批。**

# T226：S0→sender候选证据桥新范围方案（交用户批，未实施）

本项仅设计。用户已批的T224只是gen去逐块public header/心跳/UNVERIFIED；T226增加原始日志carrier、真实路由审计及S0侧只读导出，属于新范围，未批不改业务/不部署/不运行。sender553cb746的raw身份缺口由T227单独交t2处理，本方案不授权改sender。

## 1. 当前事实与可用性边界

- T221有界样本：candidates全文件0字节；watchlist32/pricer92/positions100均无block_hash；events100有hash、无market/borrower与raw topics。T223非作者三条字段事实已抽核。全量母集、oracle-only占比与可用率UNKNOWN，不能写0%或100%。T224新行已标canonical=UNVERIFIED，但没有完整scheme_c_v1证据。
- 16:00Z本轮只读源码实核：生产s0_candidate_loop.py SHA62757919038f31c5525fbafadc84616021e149a58933613b4f3ba3fa0673a258；watchlist_precompute.py SHAcbec2f7ac49265f7d9fbcfda44661ce33fe5f9a45b8617aa7de694d05f679ce7；s0_continuous.py SHA780b93a5054089be2f3cde076be7e1342fdd3d62ce71925a72701ebad82b133a。只读AST/片段，0RPC、未import生产模块。
- 生产candidate_loop::run_pricer_for_position第266行把state_block固定为first_liq_block_B0；第643行cache hit要求quote_block≤B0，年龄相对B0。现有历史研究流不能靠添hash或重打timestamp成为≤3块/6秒的新鲜LIVE数据。watchlist的已核当前块报价与历史B0分支须分清，不能说所有缓存都是B0。
- sender553实际_submit_fast把H取自signal['block']，又将同一signal整体传作候选B，因此实际入口H=B；helper的B≠H单测不证明入口支持两种不同块。第一版明确只接真实quote_block=state_block=signal_block=log.blockNumber=B的情况，不能覆盖signal.block来强配。若需H≠B，另经t2接口范围批准。

## 2. 推荐A：零新增RPC的文件证据桥

使用已有paid getLogs与已有报价/候选，不新增采集、报价RPC或feed连接。缺任何一项只写UNKNOWN诊断，不输出sender机会；原S0研究候选输出、offset、cache、统计和历史B0逻辑保留。

1. **gen补来源carrier**：以T224 gen05982211344bb2be17f9c5aa5b9d0feb76aa7398bb3f49ec79d33fd8089bd922为基线，只改同一个gen文件中的ConnectionGate.rpc_call成功paid getLogs返回切点及相关输出点。请求开始将本次内存route状态置UNKNOWN，失败不得复用先前SUCCESS；旧审计文件只追加保留，不删除。只有实际strict drpc_paid分支成功返回本次result才记录来源、接收UTC、请求区间、decoded_result_sha256及原始log对象/逐条指纹；这是解码结果的规范JSON指纹，不冒称原始HTTP字节SHA。空batch可以留审计，但不造候选。
2. **规范化来源**：source_family='drpc'，source_audit中configured_endpoint_alias/response_endpoint_alias/provider_family均用既有规范化family别名drpc，另存actual_dispatch_namespace='drpc_paid'与成功分支/批次关联。response_endpoint_alias是本地实际调度路由的规范化标识，不是RPC服务器返回的身份声明，更不证明物理后端独立。不能只抄profile开关或过期HB.active_endpoint；证明链无法只在gen取得时置UNKNOWN、报一级，不顺改另外4模块或读取key值。
3. **S0纯adapter/index**：增量读取carrier与已有完整有效quote/template，按(B,market_id,borrower)索引。raw地址、topic0和ABI indexed主体按T227修正契约重算；只接同对象且同块、原始接收时间未过6s的数据。只读既有s0_ledger_path（sender默认~/base/c112/s0/continuous_signed.jsonl）引用event_id，不生成签名。已有机会内容/真实market_params、amount/route/calldata和原S0引用无法核实时UNKNOWN，不能用template_to_candidate的DUMMY默认补齐。引用event_id相同仅作关联，不冒称交易逐对全验。
4. **独立sidecar导出**：只在上述证据全齐时，追加到新唯一目录的s1-opportunities-candidate.jsonl；未满足的写diagnostics.jsonl，带缺口与原记录指纹。与旧candidates.jsonl分开，不自动把sidecar接入sender或改LIVE消费路径。s0_candidate_loop只加纯导出调用/路径参数，不修改现有研究流、行情/交易/nonce/签名或广播代码。全部待批准实现。

原始日志只能支持同块同市场/borrower的事实，不等于当前可清算；Borrow/WithdrawCollateral取topic2，Repay/SupplyCollateral/Liquidate取topic3，market取topic1；AccrueInterest没有borrower，不用作证据。真实Liquidate日志可以作为已发生事件事实，但不能单凭它推断仍有可发送仓位或伪造新机会；现有健康/金额/报价闸仍须满足。无同对象日志、oracle-only、旧schema、旧B0、无真实quote等均UNKNOWN。canonical始终UNVERIFIED，只有sender原独立header+MC3路径可针对本候选核验。

## 3. scheme_c_v1字段与来源

|字段|类型/来源|桥必须验证与当前缺口|
|---|---|---|
|schema_version|string，adapter常量scheme_c_v1|仅schema标识，不代表验证通过；当前S0未输出|
|block B|非bool正int，实际log.blockNumber和quote/state块|四者必须同B；禁止用旧B0补当前块；当前sender入口H=B|
|block_hash|非零32字节hex，原始log.blockHash|与本批次/原行指纹对应；不能从同块其它仓位借壳|
|tx_hash/log_index|非零32字节hex/非bool非负int，原log|按同一raw项transactionHash/logIndex解码、去重与冲突拒|
|market_id|原topics[1]及真实机会market_params|等于目标市场且参数派生ID一致，不能仅信附带decoded字符串|
|borrower|按支持事件ABI取topic2或3|零填充/地址编码正确，等于机会/仓位主体，receiver不能代替|
|log|未经主体改写的原始log对象|Morpho地址、支持事件、正确topics/data/索引/块；可另附重算的decoded属性并对账|
|source_family|规范化实际成功paid分支为drpc|禁止以HB或上游自报替代实际成功调用证据|
|source_audit|本次成功分支/区间/result指纹/namespace关联|route_status SUCCESS+规范化alias一致，旧/失败/未知不继承；无物理独立性承诺|
|acquired_at_utc|本次getLogs成功返回时一次性UTC|后续读取/匹配不刷新；未来/回拨/年龄>6s拒，头状态年龄仍独立守原6s|
|canonical|UNVERIFIED常量|不能从研究cursor/data_fresh推VERIFIED；T224已给3类研究行此标记|
|机会既有signal.base_fee/参数/route/amount|原有效quote/template、与B绑定的已有来源|不增RPC补缺失、不用DUMMY构造/不改交易，完整性不足UNKNOWN|
|s0_reference关联|只读既有shadow行与event_id=B:mid:borrower|留原行/来源指纹，原S1引用闸不变；不读影子key、不签、不声称仅ID即逐对一致|

## 4. 请求批准的精确代码范围与行数量级

以下为估算，不是预埋完成数或凑行目标；具体diff超出职责时另报。

|文件/函数|业务码估算|内容|
|---|---:|---|
|gen_c112_base_shadow.py（仅该冻结模块，基线T22405982211），ConnectionGate.rpc_call与carrier输出点|70–120|实际成功审计/原log载体/接收时间与批次指纹；不回滚T224心跳/UNVERIFIED|
|tools/base_liq/research/s0_scheme_c_bridge.py（新纯函数adapter/index）|150–230|字段/ABI/同块引用验证、增量索引与严格UNKNOWN、sidecar构造|
|tools/base_liq/research/s0_candidate_loop.py（以生产62757919为基线，不取主树旧版），template_to_candidate调用后的附加导出点|30–60|只读glue/新路径参数/sidecar导出，不改变原研究输出/报价状态|
|指定离线测试模块|200–320（另计）|真实录制raw≥3 lineage、无日志/借壳/旧时间/错误来源/缺quote/reference/DUMMY拒；保留临时目录|

业务码合计250–410行，测试另计。其余4 observer冻结模块、watchlist_precompute、s0_continuous、s0_shadow_sign、sender.py/validator均0行；sender validator另走T227。gen在独立工作区/新bundle产出，不覆盖生产模块；不存在所谓gen/connection_gate.py或gen/event_parser.py拆分，当前ConnectionGate与Observer同在gen一个文件。

## 5. 成本、局限与后续闸

A设计新增RPC=0、paid CU=0、费用=$0；增加的磁盘写入/JSON指纹CPU、端到端时延与实际机会可用率尚未测，均UNKNOWN。原预算日1.9M CU/$0.57、月$10、余额<$2停、50/80%告警、公共2400/h/≤1rps与共享429暂停不变；不新接官方feed/WS、不用key2、不读真实密钥。

A很可能因缺同块自然报价或>6s而全部UNKNOWN，但当前无母集证据，不能写实际0机会或承诺有机会。不要为可用性偷放3/6/30或把历史B0改成当前块。若A无法提供可用输入，B“在新鲜B重取状态/报价”需再定RPC上界、现预算余量与行数，是独立额外范围，不包含本次A，不自动发请求。

批准后的验收：独立high按B/C规则、≥3真实raw与source/batch/quote/reference关联抽核；离线反例与原研究输出不变证明；数据缺失必须UNKNOWN。真机完整路径演练另审脚本，公共真实、paid/签/发stub；部署/运行/付费试跑须单独用户批准。不能用adapter合成假当前机会给LIVE闸，也不能把代码/离线通过当已获运行资格。

## 6. 建议用户批准原话（仅供一级审）

> 我本人批准T226方案A的新增代码范围：仅在T224 gen内追加实际成功paid getLogs的原始日志/时间/来源审计，另加S0纯文件adapter及sidecar导出；按本文250–410行数量级估算，测试另计。只代码与离线测试，不部署、不启动S0/observer/sender、不RPC、不读钱包私钥、不签不发、不启用LIVE。0新增RPC方案不承诺候选产出；无同对象日志/同块有效报价/真实来源与S0引用或超过原3块/6秒/30秒时继续UNKNOWN拒。既有日月帽、STOP/预算/资金闸不变，其余4 observer模块、S0签名/广播、watchlist与sender均不改。T227 validator修复另走t2授权；若需新鲜块报价、H≠B接口或扩大文件范围，另报我批。

此段是审批草案，不是已经获批，也不向t2发指令。
