# G024M 离线闭环证据接口
> 二级最终部分接受附注：只接受ERC20流水/真实Swap形状与失败执行费诊断、四链冻结回放及已核实raw映射。真实闭合fixture NOT_TESTED；WETH无Transfer时wrapped流缺失、顶层native去重未证，native/WETH账本NOT_VALIDATED不可用于净利或闭合。公共模块是诊断接口，完整闭合UNKNOWN，后续批只调用本模块，不能自行补闭合实现。父小修为observed加≥2Swap/顺序门控、wrapped事件强制UNKNOWN，无第三审。

`tools/onchain_research/cycle_closure.py` 导出 `analyze(tx, receipt, dust={}, chain="...", wrapped_native=set())`；不访问网络。
`tx`/receipt 必须配对；核验 txHash、blockHash、blockNumber、from/to、log 身份及唯一 logIndex。
Transfer 仅接受 ERC20 形状；Swap 仅识别有可信签名的 V2/V3 topic，并校验 indexed topics 数及 data ABI 长度；Sync 不计 Swap。
receipt logIndex 必须唯一且按 receipt 顺序递增；Swap event emitter 只证明日志来源地址，未经工厂/池注册表核验时显式 UNKNOWN。
Approval 不阻断 Transfer 分析；未知/畸形事件写入 `unknown_reasons`，不可据此断言事件完整。
WETH Deposit/Withdrawal 仅对调用者显式配置的 wrapped token 地址解释；mint/burn Transfer 与包装原生币按事件逐一配对。
成功 tx.value 只记顶层 native 账，匹配 Deposit/Withdrawal 时不重复；失败 tx 不记 value/执行 logs，gas 单列。
`actors.from/to.gross_raw` 和 `deltas_raw` 分主体输出，`union_deltas_raw` 不取代主体差额；相同 from/to 只累计一次。
`observed_token_cycle` 表示可见 token 账本中的单主体同资产双向流、≥2 已验证 Swap 且其他资产在显式 dust 内。
`full_closure`/`closed_loop` 在缺 internal-native trace 时为 UNKNOWN/null；仅失败 receipt 可明确为 false；UNKNOWN 与 false 不混用。
日志顺序、pool 地址仅作为事件证据保留，不证明交易路线、机器人身份或可执行性；净利、费用全窗、基础设施成本均 UNKNOWN。
离线重放命令：`python3 tools/onchain_research/replay_g024m.py`；只读现存冻结输入，输出到外置盘 `gen/g024m/repair-high-result/`。
正式 receipt 窗口仍为 Arbitrum 300、Unichain 27、Ink 300、Berachain 248；Berachain 两个失败补样单独保存，不并入窗口分母。
旧正式窗口保留 2026-10-11 原 raw SHA；repair 结果分别记录输入、逐链 JSON/CSV、汇总、stdout 与输出 SHA。
冻结包中真实普通 swap 和真实失败交易已作夹具；未发现满足完整证据条件的真实套利闭环，closure fixture 为 NOT TESTED，不能推导闭环率。
后续 G024 批次应直接调用该公共接口；旧 analyzer 的诊断输出不作为成功闭环依据。
