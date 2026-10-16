[ESCALATE] T558 请T1J对T545最终整源做一次完整资金A审（不是只审nonce delta）

唯一候选与全51源SHA见REQUEST.json，根已比对原作者源与独审副本逐文件同。T504/旧T537、旧T538源请求已SUPERSEDED，不从R8分叉；本源含N+1只收紧变换、R2回滚熔断、冻结native权威_load和原生SHA锚+严格扩展闭环next进度。

独审T556对nonce组件ACCEPT，87原tests0，根抽2PASS。原件字节、真实派单PID与前审溯源见INDEPENDENT-COMMITTED.json。前审T531/T542限定其历史范围，不能当作当前整个sender已有完整A审。审者conversation UUID仅自报，不借测试PID冒审者。

请覆盖全部生产调用链：
1. 入口/配置/资格材料/source依赖SHA、首次extension genesis必须真实原生与完整attempt history，不用synthetic空history/永久证据测试映射冒生产；全部纯V3路由限制在配置/入口逐腿落实。现decoder只见非空key混V2拒，不能从该用例推论所有V2必拒。decoder本轮不改。
2. native62241仅_load为资金权威，原生raw SHA自genesis不变；扩展严格重放已绑定15确认的自身尝试，第二笔nonce可前移、外部跳号/原生改字节/未闭环/UNKNOWN全拒。日/累计/回滚不双算且继承冒烟费。不得恢复daily_proof闸/追加proof。
3. frozen_bridge精确原N+8 BOUND，sender只收紧N_obs+1/deadline，不变腿/币/amount/minOut/minProfit，真实构造mono/boot300ms时效，不用读取时刻洗新鲜。minProfit地板、实际gas含L1与各wei帽不放宽。
4. 全程共享wallet flock/STOP/跨sender/次数与去重、reserve→signed→submit_started→submitted→settled或UNKNOWN，单次官方路由/明确UA/8s/无重试，official_submit_post生产默认路径确实可达。key读取只在所有签前闸之后；EIP55/value0/chain/owner/目标/calldata同原文。
5. status0只计回滚，连续10或日3.9e14停；status1净≤0一次停、UNKNOWN一次停，状态与费用不被进程/跨日重置；回执15canonical/签名hash/身份/fee<=reserve/余额差与nonce+1/链上ArbExecutedN全部绑定。

本次不新做网络/生产签发。整源A审可先并行，不把当前未齐的POSTHOC14/20、v31e通道、实盘readonly当组件代码拒绝，也不据代码审通过放真实资金。R7自闸原文待T1J审，首轮逐SHA终审必须晚于用户贴出；最终记录需完整绑定实际源/配置/桥/decoder/包/命令/全部前置PASS。目前NOT_READY。
