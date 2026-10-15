[ESCALATE] T271 latest codehash+B历史对照新方案（仅设计，0RPC；未获新运行授权）

1. **403分类与ban作用域事实**：T269原文是精确archive/token拒绝，不是已证IP封/CF挑战。新驱动先检测CF与完整HTTP/JSON形状；只有HTTP403且JSON-RPC error.code=-32602、message精确等于`Archive requests require a personal token. Get one at: https://www.allnodes.com/publicnode`才记ARCHIVE_UNSUPPORTED并停止该历史查询，不新写永久ban；其余任何4xx/CF照一级本轮裁永久停，429仍先写共享暂停并停止，不重试/不fallback。
   **需一级知情的作用域更正**：现T269不只是驱动内ban：冻结host_rpc_guard.record_ban实际写`/home/ubuntu/.cache/c2-rpc-guard/base-rpc.publicnode.com.ban`，until_epoch=4102444800/reason=HTTP_403_FORBIDDEN，23:17:48Z。root只读核实，完全未改。新驱动不能跳过此共享ban。下一包须一级明确该单条误归类archive ban的保留/纠正方式，未明确则预检0RPC拒；不自行删除/清空ban或换URL/IP规避。

2. **免费latest快照**：新获批窗口先取最新已封块header L并保存number/hash/parent/time，49地址严格用同一L（刚取得的latest快照，不再请求旧B archive；不让49个literal latest漂到不同块）。实际每块≤实时共享余量−5，自身reserve原子max2395，全机2400/h、物理≥1.05s、UA不变。若被限到快照老化、变成archive则记UNKNOWN停，不自动刷新/第二窗。49 eth_getCode非空严格hex，按原地址序列算keccak256，不把HTTP raw SHA当codehash。公共header L可跨已批独立provider核1次，具体端点随新包明确，不自行选源。

3. **B对照最小候选（建议）**：复用冻结drpc_paid router.call_eth_call(params)和原账（不改四计费模块）。调用`eth_call(call_object,{blockHash:Bhash,requireCanonical:true},state_override)`，在一个明确虚拟地址仅临时注入只含PUSH/EXTCODEHASH/MSTORE/RETURN的1280字节代码，一次返回49×32=1568字节；运行时逐地址EXTCODEHASH，对照免费L的keccak(code)。同一方法可再在Lhash跑一次作为完整逐地址对照。**没有链上部署、交易、签名、from钱包、value、nonce、SSTORE/CALL/CREATE/SELFDESTRUCT**，override只在本次只读模拟内有效，不落生产链状态。构造样本T271-EXTCODEHASH-LAYOUT-ONLY.json只落盘，未执行。
   技术根据：[Geth官方eth_call说明](https://geth.ethereum.org/docs/interacting-with-geth/rpc/ns-eth)允许可选state override；[官方对象说明](https://geth.ethereum.org/docs/interacting-with-geth/rpc/objects)说明code为调用前临时覆盖。**dRPC是否支持state override与EIP1898组合仍UNKNOWN**，T268只证明普通eth_call+EIP1898，不能外推。因此本方案须先离线固定小EVM执行器核opcode/地址顺序/返回长度/错hash翻转，再由非作者抽核≥3地址；真窗口首个批量B调用即作为兼容探针，失败记UNSUPPORTED并停，不降级number/普通latest冒充B，不自动换方法。
   本方案没有已部署且已核codehash的EXTCODEHASH helper，不能编造已有合约地址；选state override正为避免新增部署/资金动作。若一级不准该模拟方式，就维持缺证并另裁，不在付费轨直接加eth_getCode白名单。

4. **成本与预算（待批上界）**：free L header1+49getCode+独立Lheader1=51；同此前实际free4合计55≤原总60，但窗口/端点/ban处置须新批，不因数学余量自行跑。paid至多2（B批量1+L批量1），冻结账模型每attempt20CU/$0.000006，最多40CU/$0.000012，发出即记/失败不退；日帽/告警/累计$7报$8停/429全部保留，不查询provider后台。call gas暂拟300000、body<16KiB需离线实测后钉manifest；供应商对该复杂payload实际费率未有原证，不能宣称实际CU与冻结模型一定相同，若一级要求上游费表先证则阻断。

5. **证明边界**：EXTCODEHASH在B/L均与runtime code匹配，只证明所钉两状态点的运行时代码身份；**不能据此证明代理implementation/配置在整个[B,L]未改过**。proxy→aggregator、oracle/vault getters仍取既有B raw与对应epoch；缺B配置/代理升级链的市场继续UNKNOWN。非代理/不可变路线须逐地址官方实现+实际bytecode/不可替换事实，不以名字或相同起末价断言。未通过的地址/市场不进LIVE；本轮补齐codehash本身也不等于仓位/新鲜度/发送资格全过。

6. **改动范围**：仅新唯一stage只读collector/manifest/classifier，既有业务cf73与四计费模块0行；publicnode共享ban不动，observer/S0/continuous/S1不启停、不读钱包key、不新feed。实现与单次运行待一级审本方案及范围后明确，不擅跑。下一份晨间原文目前依BASE-MORNING-BLOCKERS-T270-CN.md列阻断，不伪造已就绪部署令。
