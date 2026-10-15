覆盖 1 条已验证路线，不代表快线具备可营利能力。
unattended, execute the authorized code and offline tests now. Do not ask Proceed; a plan alone is not delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建/Delete File；产物只追加新路径；测试临时目录mkdtemp或Rust keep/into_path只建不删。禁宽ps/args/cmdline/environ，已知PID只查安全字段。不得读取生产key/secrets/钱包，不触生产账本/锁/STOP/LIVE/feed/nitro/节点~/rh，不签/发送任何真实交易，不改AGENTS。

T236，一级18:04Z已ACCEPT G2规格并明确codex exec gpt-6-luna high写码，代码态+离线，0发送。模型会话控制面在Mac；所有代码与工程命令须通过 ssh -o BatchMode=yes d3-111-claude 在AMD执行，禁止Mac本地编译/回放/写工程源码。唯一工程写目录ROOT=/data2/liq-g2-stage-a-macctl-20261015T181300Z，CWD=/data2/liq-g2-stage-a-macctl-20261015T181300Z/worktree；所有源码、依赖新副本、cargo target、TMPDIR、测试/回放/报告写在ROOT下。不能写/home或/data，不能在Mac、实盘机、RH节点机编译或跑代码agent。本轮0链RPC、0feed连接（节点负载由此不增加）。只读已有AMD/data2源与fixture；不安装/下载依赖，不联网。模型CLI自身调用模型服务是执行器控制面，不是程序允许联网。

最高四条修正（已替代审前版本冲突段）：
1. 阶段A仅覆盖已验M4的1条池对路线/单方向，所有报告首句必须“覆盖 1 条已验证路线，不代表快线具备可营利能力。” 禁称“快线打通/可上线”，无实际利润/胜率结论。阶段B才用未来R5已验路线清单，本轮不拓路线。
2. 签名CPU必须本轮用合成测试key（非生产key/非生产账户）在全阻网环境实测，报独立同事件段时间，不把2ms预算写UNKNOWN或拼G1旧样本。冻结R2FileSigner固定EOA检查不能绕：禁止patch nw.EOA/strict_eoa、禁止__new__绕构造、禁止禁校验参数。先核该接口可否合法装载合成账户。若固定EOA导致构造必拒，保留该明确拒例；同时可用同SHA r2_sender.safe_signer_factory(path, expected=合成测试地址)合法保留地址一致性检查来实测同一已审Account签名原语CPU，结果必须标“测试key/参数化已审工厂，非R2FileSigner生产装载通过”，并在报告单列这一接口差异，不能冒充满足R2FileSigner装载。只有本地合成payload、内存raw签名，不落rawtx或key内容进日志；公开固定测试key可写ROOT专用0600测试文件，生产路径拒例必须拦截。不得为满足签名测试修改冻结源/固定生产EOA或找真实key。
3. 全部工程产物只在AMD/data2；作业nice10，总RSS≤4GiB，cargo build/test -j2，release离线。每个编译/回放子进程限制地址空间≤4GiB（模型控制面若需大虚拟地址，RSS仍≤4GiB）；全任务总并发不超过2工作线程，避免挤占正在优先的T045/T044。不要运行节点RPC，不拖追块。
4. 下一轮非作者审用agy flash-high；零交付/空退出只同账号重试一次，第二次仍空报一级，由一级派sonnet；不得第三次/自行换codex。你本轮是已批准作者，不自己派复核。

只读上下文（已在AMD）：
- 已验M4完整源码：/data2/liq-m4-build-20261015T053418Z/source（rh_preexec/rh_quote等）；原目录不得编辑/构建写入。冻结G1二进制SHA75d2acc30f829c88632f3b0eb937881f298717c81fafc93bbd7c31203d4854e9。源码有后续父字段patch，必须先核下项driver的build_provenance再做自己的新source closure，不能把老binary冒新编译。
- /data2/liq-m4-parent26-bound-pkg-20261015T124710Z：driver.py、fixture-manifest.json、source_patch/m4_g1_trigger_prefix.rs、source/rh_preexec/src/blockpack.rs、inputs；fixture build_provenance：CLI302d17e57be90effcbddc5911d0d7562810f2948b1ee97dd19f68d9e210f2dd2，blockpack915512ef4494b37121c6d8b92290037e6a587205b45dbe1f5641b9739775f921，driver1731af0aafb7c29bce88cf3d1d08295d90ea6f9771ca51d46450aca4988e26a8。
- /data2/t1-m4-batch-20261015T133942Z/replay 与samples/raw：46有效/43重块，E5-2686v4，上轮span p50=1.550348ms仅作参考，不可拼本轮时间。真实同一池对完整地址从fixture读（V3 0x52e65B17fB6E5BA00Ed806f37Afcd2DaA50271Ca，V2以0x8803开头，禁止用缩写当地址）。
- ROOT/reference/r8 下冻结通用组件+input-source-manifest.json（原文件逐SHA精确复制）；ROOT/reference/G2-ACCEPTED-SPEC.md是审前spec，一级批准四条修正以本派码spec为准。R8不是当前冒烟候选，不得重写/回退T045。当前唯一冒烟T045标识SHA在ROOT/reference/T045-AUTHORITY.json；这里只取冻结通用原语作测试，不跑冒烟协调器，不动其本地账本/费用规则。

必须交付可执行代码与原输出，不是设计稿：
A. Rust常驻增量接口：真实已取raw tx/typed reencoding fixture→M4 decode/type0/2→parent状态缓存→前缀增量REVM→实际池后态→同一环路报价/ABI；不每tx spawn二进制，不读整包计时冒热路径。0x6a/0x64与预编译桩沿G1；cache miss≠0/receipt或pool oracle不符/重组/epoch错都拒。
B. 固定DecisionEnvelope（长度帽、完整trigger/quote_N/hash/prefix/boot/seq/mono/池腿方向/amount/gross/calldata SHA/依赖SHA/epoch/缺证字段）；常驻有界IPC连接Python桥，单并发、backpressure、禁shell拼参。桥仅record-only到已审签名器边界；提交器仅允许冻结AuditedOfficialSubmit注入fake post，在全网络阻断下测试官方URL/UA/单次无回退/错误即止。全构建不得含可开LIVE选项。
C. 生产读取、estimateGas、签名key/网络延迟保持未测证据域，不能stub为0ms算“生产≤10ms”；合成测试keyCPU必须本轮新测、同事件录时，并保留地址错误拒例。签名原始字节不落日志/磁盘。量真实IPC与实际函数，不从旧测量JSON抄数。
D. 连续单事件同主机mono时间：ingress/decode/apply/quote/ABI/IPC/gates/signCPU/submitStub/ack，每阶段分列及连续span（含队列与开销），p50/p90/p99/max/n，目标≤10ms不预写PASS。至少20不同有效真fixture（≥5重块），计入失败分母；G1为typed_rpc_fields_reencoded而非真实feed封包时必须明确feed decode证据缺口，不说全链网络已达标。
E. 至少3有意义反例：坏/漏cache、gap/重复事件、错epoch/hash/nonce/状态，低利润、长度/队列满、冻结依赖SHA错误、key错地址、mocksubmit拒绝不重试；阻网测试与key/生产文件拦截证明0真实钱包访问/0发送。只建不删。

工程资源与完成窗口：先18min检查点（脚本+源码+实际compile/test状态），总工程本轮≤45min；后台编译/回放仅本任务ROOT允许，留实际PID/命令/SHA、日志/exit，主模型完成时如未完如实PENDING。不能改他人target或任何缓存原件；新target与TMPDIR在ROOT。若现有离线依赖不足，只报精确缺项，不联网安装。代码及报告都保留原版到新路径。
交付ROOT/out/REPORT-CN.md（首句限定范围）、manifest、相对源diff、编译/测试stdout/stderr/exit、逐事件timing.jsonl、汇总脚本、CPU/RSS与源/二进制SHA、未测与限制。测试fixture/测试key标明合成部分，不生成真钱命令/授权原文，不派额外agent。退出时最后答复只给真实产物路径/状态/主要数字或阻断。
