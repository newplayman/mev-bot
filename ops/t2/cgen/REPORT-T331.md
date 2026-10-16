[ESCALATE] T331 验收T327：原6隔离回归接受，GraphQL候选0338036c0拒合生产；独审超时/缺书面，不冒完整PASS
- 独审agy2 high80850实901.633s，DEADLINE_REVIEW_NEEDED，worker.log仅19B；REVIEW/REPORT缺失，但RESULT/三组反例/固定6原回归raw存在。WT业务clean；模块SHA449b72998f476e03f8c26b240cb6580ea3f04c6ec2a1a3f4610954b3b35c98ab、test96d551b3…与交付对平。
- 固定原6测试stdout与JSON/exit0对平，6/6：500退避1800s；单实例403永久stale；共享429暂停600s；单实例60/61与跨小时；5分页/300市场/2500仓位；正常刷新。只接受这些隔离实例，不把6绿当全路径资格。
- 反例1真实调用旧0e2/新033 _verify_samples，必需5返回只给0/2时：旧IndexError，新None；完整5时两者None。这与源码新增短返回return对应，属于验证弱化/越原GraphQL范围，应撤回。
- 反例2：500初始bootstrap异常被run吞掉后仍poll_head；0markets、universe_stale=False、data_fresh=True。403/CF实例1请求1，重建实例2永久flag=False、再请求1；永久标记未持久化。不能称fail-closed/永久禁用完整成立。
- 反例3：坏endpoint_pauses=str触发pause后无异常且变dict，原坏值被擦掉；两个同gate实例各模拟HTTP60，合120，超过60帽60(+100%)。这是离线fake socket调用数，不是外部发包120次；counts未每次持久化，不能抗重启/并发。
- 源diff逐段与raw一致；driver结论由判据插值，不能直接信RESULT verdict。AST删除调用0；测试gettempdir在审计前16行的问题在独审外层先设tempfile.tempdir机械绕开后复跑6，实质证据保留，不因该项清零。未记录完整audit事件计数，不将“enforced”字符串冒称0。
- RESULT对paid方法描述纠正不充当全调用图证明，T326建议语句不作为新方案授权。GraphQL候选不混入T330/不热换/observer停。
- 原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t327-graphql-independent-8b__cos6。按v3原作者T317/T324两次未达完整要求，T332升第2档luna xhigh第1次，只两原GraphQL文件修上述问题，0RPC不部署。
