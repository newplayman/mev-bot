[ESCALATE] T240 R5→sender字段合同已就绪，待一级审后影子侧实现
- 表：ops/c2/liq/r5-sender-field-contract-T240-20261015T182200Z/FIELD-MAPPING-CN.md；SHA5dbd557f34dd9752fec95b6c67ec1d2a4b55fbb97bf97a3a686c4f4e28df91b6。AST抽出21个必需顶层字段，整数tuple另核，原消费源SHAba3b76a2…已记。
- 不仅boot_id：schema标识/时钟mono纳秒与同boot/producer源SHA/当前nonce与费用/cross_sender同轮原件/survival三块/最终calldata estimate均有来源缺口；不得补0/True或给历史候选刷新时间。
- 精确请求差异：sender硬钉simulateV1 validation=true、traceTransfers=true；R4为false且缺traceTransfers，必须真实重采而非改请求再借旧响应。raw JSONL行引用≠消费者独立metadata文件(path+SHA)，HTTP状态需实际来源。
- registry/route摘要也不一致：R4 e750… vs sender固定ea9…，sender规范为ABI归一计划SHA；扩库不能自动过旧9路线准入，表明确资格/绑定待定。
- 真首阳性slack0且后3块回滚，只能作经过解析后仍拒绝的golden；正向三块证据PENDING。不修改sender检查/源，无RPC/签发。
- 一级18:18裁登记：T044依赖rebase由t2原作者在T045 F1/F2修复版上做，未另派；真实慢线目标≤250ms/未知，10ms仅Rust；300行规格未被600放宽。fsync/长连接/子集刷新/失败计时/资格语义与Linux依赖问题一次归既定作者，当前NOT_READY。
- 本轮未向t2发指令；G2作者22270、T045作者25097继续，源码增量交后由一级派审。
