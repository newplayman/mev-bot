# T252 / 同业务G2-S T249续作：机器代号澄清，codex luna xhigh
只覆盖 1 条已验证路线，不代表快线可营利。
你是三级单一作者，直接在已授权范围写代码/测试，不另派执行者或向其他窗口下指令。上一轮把“AMD”机器代号误当CPU厂商限制，属于spec歧义，按PROTOCOL v3不计质量失败。项目中的AMD就是已配置SSH别名d3-111-claude所达的家庭研究计算机，Intel Xeon E5-2686 v4是早已核准的该机CPU（G1全程也在此机实测）；AMD不是要求AMD品牌CPU，不需要更换机器或额外授权。此澄清不允许进入Ohio/nitro节点机。

继续同一原作者会话01a140f3-9151-7c73-9f83-f4bb339fddbd与同一AMD ROOT=/data2/liq-g2-s-20261015T190010Z；工程CWD=ROOT/worktree。沿原T249 spec（SHAfff9f58d1cab1c2aab65b2a3cc5bb577974359381112a8a62ccb3f21be6baa9d）全部M1–M9，不回R8分叉；基线manifest3a8588ad2cc8a243393f1043bf04966596c6b46e90da05fcbd019b2a527f55e0、原Cargo.lock ba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631不伪称新版本。先列当前ROOT新增代码相对baseline diff/SHA，保存上一轮任何改动/测试中断与未知退出，不删/不重建/不清空。旧测试未完成不认通过，先从原件查清再跑适量必要检查。

新轮输出只追加ROOT/out-resume-xhigh-20261015T192148Z；TMPDIR/target/cargo-home仍ROOT内独立，nice10/≤4GiB/-j2/offline。Mac仅CLI控制，不写工程源码/编译/回放；0链RPC/0外部连接/0生产key/0真实签名发送/0生产账本锁STOP变动；测试只合成key和本地桩。禁止rm/unlink/rmtree/os.remove/TempDir自动清理/Delete File/覆盖重建、禁宽ps/args/cmdline/environ，已知PID仅安全字段。不要再停在厂商歧义，不换端点、不绕过安全审核；其他真实阻断记录原件报c2。

目标先交一份可运行Rust stageA：常驻增量接口到本地合成签名→意图一次真实fdatasync→桩提交/首回执；预算令牌UID/序号/boot与STOP/nonce/gas wei不变量全在，生产网络UNKNOWN。AMD fs场地元数据、原始tests/replay/逐事件计时/失败分母真实交付。没有20事件就如实partial，不预写PASS；不把PythonIPC旧样本拼本链。D并行，53召回留阶段B，不等D才做阶段A。
20min工程检查点，总45min；报告ROOT/out-resume-xhigh-20261015T192148Z/REPORT-CN.md以及新manifest、源码/依赖/锁/二进制全SHA、原stdout/stderr/exit；不改共享ART报告或TASKS，状态只写本轮OUT由c2登记。


## 一级 2026-10-15T19:40Z 用户令增补（T258，验收必需）
RH 热路径端到端口径为 feed 消息到达我方主机 → 排序器受理 submit_ack：≤20ms 及格、≤5ms 目标。现有候选→submit_begin ≤10ms CPU 合同不变，发现段0.8ms预算不变，超界 SEARCH_TRUNCATED。
新增必须输出：排序器广播/出块→我方9642 ingress到达分布；submit_begin→submit_ack真实往返；整链p50/p90/p99/max及失败分母、丢弃/UNKNOWN数。广播到达基线与主机本地端到端分开列（前者在本地计时起点之前）；另列①到达+CPU+②提交的全程分解，不混淆两个起点。时钟不可比或缺锚时标UNKNOWN，不跨clock域相减。
本阶段0真实外连、0生产key、0真实签发依然不变；缺真实网络段时必须UNKNOWN，不能以stub=0/估算或旧样本拼接宣称≤20ms/≤5ms。阶段A逐段列出已测/未测与距20ms/5ms差距，缺段则差距UNKNOWN。合成测试key仅离线CPU签名，不落原始签名字节。
本附录不授权新增feed/中继连接或生产发送；这些只在用户授权窗口测量。阶段A仍只覆盖一条已验证路线，不代表快线可营利。
