T595 唯一最终候选为 candidate-final-r3。原 T579 及本 ROOT 试验版本不作为这次最终源。

| 实际阶段 | 最终候选中的位置与核验 |
|---|---|
| 原正式入口 | src/arb_candidate.py:1088 → r7_batch.main；这两个文件逐字未改，producer九字段不变 |
| 输入分层 | record_inputs.py:43；保留原sender gas/asset/deploy/cross与原SHA校验，增加明确SENDER_MATERIAL_LAYER；shadow observation/universe schema不能装作sender输入。T440四件单独留在references/shadow-screen-t440 |
| 原登记门与新增scope | record_inputs.py:156；保留原逐token PROVEN_ZERO_TAX、原件SHA/chain/runtime/token/origin/evidence_kind及池登记门，再进入候选scope；并非退回两字段 |
| 真正record派生 | record_inputs.py:166 → tax_scope.context :55；从实际冻结bridge原final与N+1变换、原raw记录SHA、原mono/boot、实际header N/hash、owner/EXEC构造上下文，不读取producer额外路径 |
| qualifier自身一致性 | tax_scope.assert_sender_plan :73；对实际传入DecodedPlan和config重新核token/pool/方向/minOut/sqrt/金额/minProfit/deadline、原/最终SHA，以及只改N+1的字节映射，不能传旧context配新plan |
| 精确点及审查绑定 | tax_scope.load_point :110；scope必须完整等于sender上下文；仅EXACT_CANDIDATE_POINT，独立review subject SHA钉整份原件引用；只有primary/ACCEPT/PROVEN文字不足。TRANSFER_SCREEN、观察false、未知kind、过期/旧N/错Nhash均拒 |
| 原始执行事实消费 | tax_scope.verify_execution :162；消费已审execution-facts与原request/response字段路径映射，校验同N执行锚、非默认N+1、无override、真实owner→EXEC最终data、status1、逐腿方向/离散精确金额/传递金额链、逐转移借贷双方实际余额差、借还与贷款方净0；metadata数值必须逐项等于raw字段 |
| 完整实际tx shape | tax_scope.verify_transaction :216；将原执行request中的from/to/value/data/type/chainId/nonce/gas/maxFee/priority与本次实际签名前参数匹配。estimate之后、reserve之前已检查，最后签名shape门再次检查，不用benchmark nonce |
| 代码与代理scope | tax_scope.contract_nodes :234；token/pool及递归impl闭包必须齐；编译输出runtime逐字节指纹匹配，源码文件SHA闭包及静态proxy/state审件必须绑定。DIRECT_COMPILED不能由EIP1967零槽推出；EIP1967_IMPL需要同N槽原请求响应、同N/hash原header、实现code与实现自身解析；未知代理/循环/漏impl/漏state拒 |
| 当前代码读入 | tax_scope.prepare :305；只调用原已批准eth_getCode，按原N读取闭包中每个token/pool/implementation，代码keccak与审定scope匹配。SHA256和keccak分名保留，不凭旧proxy-runtime推实现不变 |
| 锁内及末闸复核 | arb_runtime_adapter.read_snapshot :1464、estimate_final_shape :1761 → tax_scope.refresh :335；锁内原最新nonce/费用/头闸保留，scope读完后再核原latest head。verify_estimated_signing_shape :1842再核scope与完整tx，之后仍执行原300ms检查 |
| live来源闭包 | arb_runtime_adapter.verify_live_input_bindings :1811；scope proof、fact、review、compiler/source、槽/header及raw RPC pair全部递归纳入最终ART host_files。缺实际生产证据仍NOT_READY，readonly不要求未来的最终ART |

新增代码没有税事实采集器，没有调用eth_getStorageAt或eth_simulateV1的网络实现，也没有扩展READ_METHODS。两方法的原件只能是已存在、经另审的数据输入。新增consumer schema和raw_bindings是待非作者/一级审核的消费接口；它不能证明字段路径的真实业务语义或自行授权生产，尚缺实际原证/适配审件时一律拒。

合成fixture把非原生示例字段明确命名为SYNTHETIC_REVIEWED_BALANCE_FACTS_NOT_NATIVE_RPC_SCHEMA，所有审件MOCK_ACCEPT/来源synthetic、production_eligible=false。这些文件只用于离线正控，不冒真实节点返回、静态编译证明、真实收益或生产税资格。
