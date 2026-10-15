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


## T265：同一作者、第二档gpt-6-luna xhigh第2次
续同作者01a140f3-9151-7c73-9f83-f4bb339fddbd。T252作为第1次真实交付partial，源5SHA/原24tests/BUILD0/trace根核；本次第2次若仍不达标报一级派sonnet，不第3次自动续作。首轮厂商品牌歧义不计失败不变。
ROOT仍/data2/liq-g2-s-20261015T190010Z，仅新输出OUT=/data2/liq-g2-s-20261015T190010Z/out-xhigh2-20261015T200634Z。首先将当前5个已manifest源码原字节保存新唯一prior-source目录+SHA；原OUT及所有旧测试文件不动、不覆盖、不删。然后在同一worktree增量修；必须继续同一个作者/基线，不另建实现或重复已有组件。
上轮已证：out-resume-xhigh-20261015T192148Z/SOURCE-MANIFEST.json eabd917cc948f41fee2f9092b64b42ea0b5e264adaf26003132921b81b8aa462；Cargo.lock仍ba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631，BUILD-021 24PASS/exit0，BUILD-022二进制711ef274cbc1ee0bb67ace337bb3e95cb5e43c62ebe0a669d61438a4209e929e。真实事件/路线回放0，ingress/decode/apply/quote=null；不得把此partial当整链完成。fdatasync写入样本52.619ms与strace样本1.147ms均仅单次不作分布，生产UNKNOWN。
本轮唯一主要目标：把T236已有真实fixture的 ingress/decode/增量REVM/报价实际接到常驻StageAWorker→合成测试key签名→意图恰好一次真实fdatasync→本地桩ACK/首回执。不要再造一套只接预构Candidate的测试类。先1条已验证历史路线/1个完整有效事件交原证，再扩≥20不同有效事件与重组负例；重复同事件不能冒20不同样本，缺样本如实partial。D在途，本次不等D，直接复用现有T236报价器，D StageB再合流。首句原文不代表实际已有路线，报告紧跟实际数。
必须可运行的命令行record-only入口，复用T236真实fixture适配器和raw来源SHA，给精确命令。不得修改生产key/网络配置、不得真实外连；所有submit只能localhost。各CPU段来自同一事件同一mono时钟连续span，整段记录ingress/decode/apply/quote/budget/sign/fdatasync/submit_ack/receipt_first，p50/p90/p99/max/n/失败分母，缺段null，禁拼旧样本/网络0。T25820ms及格5ms目标、CPU10ms、D发现800us都不变，真实中继和排序器网段一律UNKNOWN。
签名应是实际测试key的Ethereum chain4663 EIP-1559交易构造/签名与recover校验，使用真实fixture calldata/无生产key；不要仅签候选JSON摘要就冒以太坊signed_tx。任何签名/原始交易字节仅内存、drop零化，日志/trace只能哈希、计时和安全元数据，禁止落原始签名字节。不得为加速省一次fdatasync或偷偷引入额外热路径同步。
补最低崩溃负例：意图写前/写后未同步/同步后未发/ACK后未结，各重启均无自动重发；短写/同步失败不发；单在途/额度令牌不可跨token重复花、UNKNOWN阻断。新测试真跑而非只列缺项。剩余原M1-M9与STOP/wallet生命周期锁/UID/boot/seq/固定wei闸不放宽；最终闸先于key触达。只合成key与ROOT内临时锁，0真钱。
公共锁协调：G2-D R2的 /data2/liq-g2-d-r2-20261015T192452Z/out/LOCK-CHANGE-REQUEST.json 8f8e8fdd164023042e3661fd209df4e8a1912a2096002052159c331aee771c0b 已交。你是唯一公共锁维护者，可在新唯一proposal目录给精确统一锁/包条目/新SHA供D复用，不动其ROOT，不为本轮StageA等D；若需要新依赖，只能利用现有离线cache，禁联网下载/cargo update。所有锁变更须列diff，不再假称与旧锁全同。
20min检查点/45min交付窗口，工程只AMD/data2/nice10/≤4GiB/-j2/offline，禁止自动清理和宽ps，0链RPC/外部连接/生产key/签发。只报本轮真实实现及未达标项，不在ART写共享报告。
