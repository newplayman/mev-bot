# 非作者独审待办

状态：PENDING_NON_AUTHOR。作者测试与二级抽查不占独审角色；本文件没有审查结论。独审前应以 SOURCE-MANIFEST 和 OUTPUT-MANIFEST 核实内容未变。

- [ ] 复核官方参考快照与 node shim 的差异，尤其 geth/Goja bigint、Uint8Array、getState、step/fault error、enter/exit 时序；不得把 Node 断言当实际 RH 支持。
- [ ] 复核 DELEGATECALL/CALLCODE 继承 storage、codeTarget 与实际代码来源 UNKNOWN；单独检查异常 frame、depth/storage 不符时不记伪状态。
- [ ] 检查 SSTORE proposed 与同frame/depth/storage、PC+1/栈长后的 db 观测分离；末步/exit/OOG/fault、下一opcode error 一律保守 UNKNOWN。
- [ ] 检查 SLOAD/KECCAK 结果只来自后续栈；错key、未知slot、64B内存扩展/边界不能升级为balance slot。检查未知汇总未覆盖原始记录。
- [ ] 检查子/祖先 revert 传播，以及 STEP_LOCAL 和 RESULT_DB_FINAL 区分。异常、截断、无法最终读的 finalStateCoverage 明确UNKNOWN。
- [ ] 对 event160/frame96/depth64/slot32/内存65536/calldata1536/累计88000 预算逐项复核；帧 future 字段预留512是否足够，ASCII/UTF8和RPC envelope131072总帽是否成立。
- [ ] 逐项复核 ID6310..6314、顺序/role、body bytes/SHA/index，以及2569B内层JSON与1220B calldata/minProfit原字节不变。
- [ ] 分别审查 BlockNumberOrHash 解析与 TraceCall hash执行分支；不假定 requireCanonical 被执行；裁决固定hash+最终N头的非原子性限制。
- [ ] 复核12个原符号逐字复用、read1提取段机械一致和100行transport最小diff。真实HTTPResponse62/45 EOF、partial、completion_unknown、无cap+1及累计帽先写前判断。
- [ ] 复核失败attempt已计数且未重跑，diag不可更换重置，27+5=32后+1拒绝，旧carry SHA/尾hash/counters均鲜核；正式共享carry/lock没有打开。
- [ ] 核对逐RPC时间来自共用transport实际调用位置；失败/close异常保留，UTC/mono缺失或回拨停止。其值不代表wire时刻或Ohio sender延迟。
- [ ] 确认 formal_phase_gate 无条件阻断，execute_fixture 不能作为正式runner。新批准contract/文件SHA/path检查虽已实现，host/P4/旧研究writer证据来源与正式接线仍缺失；不得以草案代替批准。
- [ ] 核对首轮相对路径失败、main(['--run'])进程内硬拒绝、官网TLS EOF旧件仍完整保留；确认最终测试未调用--run。
- [ ] 确认二级acceptance是抽查，不是独审。当前不得取正式锁、消费余5、stage远程output、探测node或做生产/资金操作。
