# T234 RH G2 Rust 快线集成规格（待一级审，不派码/不发送）

依据：一级2026-10-15T17:51Z G2指令；用户参加同块竞争决定。并行长线，不挤占T045冒烟、T044慢线sender。本文是代码态/离线集成合同，不是钱包、部署、LIVE或连接官方feed的授权。

执行器：一级审查ACCEPT后，本线一次性codex exec / gpt-6-luna high（一级明确选择codex-exec，涉及既有签发组件接线例外）。新唯一worktree，先18min工程检查点，长编译交获准AMD后台。此刻不启动。下一轮独立审查使用agy flash-high。

派码spec首段须原样带：禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建；产物只追加新路径；临时目录mkdtemp或Rust keep/into_path只建不删；禁宽ps/args/cmdline/environ，只查已知PID安全字段；禁读key/secrets；测试socket阻断。不得修改AGENTS、冻结依赖或他人分支，不碰生产ledger/wallet锁/STOP/LIVE/nitro/节点~/rh。AMD新产物只放/data2，nice10/≤4GiB/构建-j2，节点机不跑代码agent、不编译。

## 1. 已有基线与范围

- G1接受证据：外置 `codex-t2/c2liq/t1-m4-batch-20261015T133942Z/ROOT-T1-M4-BATCH-ACCEPTANCE.json` 与 REPORT-CN.md（绝对根 `/Volumes/My Passport/Local-Migrations/`）。二进制SHA `75d2acc30f829c88632f3b0eb937881f298717c81fafc93bbd7c31203d4854e9`；46有效块/43重块/连续span p50=1.550348ms，重块p95=2.288006ms，CPU Intel Xeon E5-2686v4。
- 可复用源与精确输入：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-m4-parent26-bound-replay-20261015T124710Z/pkg/`，source/、driver.py、root-package-manifest.json/SOURCE-MANIFEST、inputs/、parent26-raw/；新样本 raw/replay/samples 在上述t1-m4-batch目录。先核全源manifest，再定位真实Rust增量入口，不凭旧函数名假接。
- 现G1仅V3 `0x52e65B17fB6E5BA00Ed806f37Afcd2DaA50271Ca` + V2 `0x8803…`这一个已验证池对、已支持方向；必须从输入完整地址绑定，不能用缩写作地址。先把此真实窄路线走通，不做万能执行器、不自动扩V4/hook。
- R8冻结通用原语（只读）=`ROOT/ops/c2/liq/rh-t197-smoke-dynamic-20261015T161223Z`，ROOT是本spec所在仓库根。create_entrypoint.py SHA `ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b`（R2FileSigner/AuditedOfficialSubmit），r2_sender.py `98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`，head_gate.py `5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac`。不改这些文件，不另写签名或广播，不调用CREATE专属prepare/execute。
- T045的native_wei `78646f76…`及新配置仍在非作者审查，不能偷当已审依赖；若集成确须它，只能在依赖表标PENDING_ACCEPTANCE，验收后再冻结绑定，不隐式import另版本。

## 2. 接线方案

1. `FeedIngress`接口：接已有录制原始消息/逐tx时间戳的回放读取器；代码预留节点中继9642适配，离线阶段socket全阻断，不打开任何feed连接。官方录制已07:38:59Z到期，不自动恢复、不新开官方feed。真实捕获记录缺字段/boot或gap不明则INVALID_INPUT，不伪造到达时间。
2. 每笔raw tx到达→解码(type0/2)→以父块末已核状态缓存增量REVM执行至当前prefix→更新真实池后态→已支持环路报价→ABI计划。0x6a/0x64 ArbOS只按已审G1规则跳过、预编译桩沿用。账户/槽缺失≠0，cache miss/receipt或slot后态不一致即不产候选；包含竞品之前的触发prefix，不能用竞品吃完机会的块末态替代。
3. 输出`DecisionEnvelope`：chainId4663、quote_N/hash、prefix_idx/trigger_txhash、source boot/mono/seq、所有规范池/方向/金额、毛利与gas证据域、minProfit规则、最终calldata SHA、缓存epoch/缺失计数、目标合约及依赖manifest SHA；不塞签名或key。内存常驻Rust worker，不能每笔spawn一次完整二进制/重读12MB块包。
4. `AuditedSenderBridge`：独立常驻有界Unix socket或pipe，单并发、固定schema+长度帽+backpressure；Rust只发结构化DecisionEnvelope，不通过shell/命令行插值任何payload。Python桥复用R8冻结通用原语，默认`record-only`，到签名器边界前停，真实submit入口不可由CLI或输入消息激活。不能新写secp256k1/nonce管理/重试/路由fallback。签发所需资格/账本/现金护栏不因快线删除，缺证则拒绝。
5. 发送桩分层：生产R2FileSigner不构造、不读真实key；记录“到达已审signer边界”的计时/待签字段摘要。AuditedOfficialSubmit仅可在阻网测试中注入内存fake post，禁止真实submit_once出网；签名原始字节和request body不落盘。整个构建不可包含可开启的LIVE模式，真正发送是后续单独用户t2合同。
6. 带epoch的预热只读快照接口独立于热路径，不在本轮启动后台RPC。负债/nonce/baseFee/余额等通过明确测试来源注入；快照UNKNOWN/过期/跨块/重组，或pool/state过期不能进sender。可注入≠可信，必须明示source及验收域。热路径中estimateGas等同步网络调用不能在benchmark里偷偷stub为0ms冒“生产≤10ms”。

## 3. 逐段时间合同

同一事件、同一进程/同一主机单调时钟；跨进程用同boot CLOCK_MONOTONIC并保留接收/发送点，不能跨机直接减mono。每事件记录t_ingress→decode→apply→quote→ABI→IPC→gate_ready→signer_boundary→submit_stub_ack；禁止只计某几个快段拼接为整链。

| 段 | 设计预算 | 验收数的证据域 |
|---|---:|---|
| 已捕获原始消息解码 | 0.5ms | 真实录制逐笔回放、实际CPU计时 |
| 增量REVM+池状态就绪 | 2.0ms | 真fixture、cache miss=0、oracle/receipt一致 |
| 环路报价+ABI | 1.0ms | 实际报价/编码，非预存结论 |
| Rust→Python桥+静态/快照闸 | 1.0ms | 真实IPC/实际运行闸，注入数据来源分列 |
| 已审签名组件CPU | 2.0ms | 本轮默认不调用真实signer；缺实测记UNKNOWN |
| 提交适配/序列化至桩ACK | 0.5ms | 实测桩，不包括排序器网络 |
| 余量（队列/调度） | 3.0ms | 实际队列，不用预算充测量 |

目标整链≤10ms，报告p50/p90/p99、max、n与失败/拥挤/排队分层，不擅自将目标改成合格。现阶段能实测的是“真实raw回放→签名器边界”和“桩处理”，真实key签名/官方网络未测就UNKNOWN，不能把桩≤10ms写成真实G2全链通过。G1已有测试key签名可作为单独对照，不能拼接旧样本时间作为本链新测值。为本轮计时而绕过R2FileSigner的固定EOA检查也不允许。

## 4. 首轮验收与交付

- 使用已捕获真实逐tx feed原文+对应prestate/同N oracle；若G1fixture没有feed封包，单列fixture域，缺少feed decode端到端证据不能称满足。至少20不同有效块、≥5重块(swap≥5)，包含已验46块池对的兼容回归，真实录制sha+source逐条可追。
- 正向：实际incremental Rust调用→报价与plan→常驻IPC→record-only signer边界，CPU/release及二进制SHA落盘。负向：gap、坏tx、错epoch/chain/hash、漏槽、reorg、无利润/阈下、桥重连/队列满、重复事件、missing qualification/STOP；全部阻断，不触发签名/网络。
- 阻网与key/生产文件读取audit必须证明0；source/diff禁删扫描0。至少3事件由非作者按原始消息/后态/ABI重放；测试脚本不能自动删除临时目录。
- 出源/依赖闭包manifest、源diff、原始compile/test/replay stdout/stderr/exit、每事件分段JSONL、独立汇总脚本、CPU/资源计数/失败分母。不是一页计划或预写结果。
- 交付依次：阶段A代码+离线回放/边界证据→非作者flash-high审→一级判；任何真实feed连接/真钱测试另行报一级，由用户t2原话处理。T045/T044验收与生产路径优先，此长线不能挤占其资源。
