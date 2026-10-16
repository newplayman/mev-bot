禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir Drop/os.replace/Delete File/覆盖重建；旧原件只读，新路径独占追加。临时目录 mkdtemp 或 Rust keep/into_path 只建不删。禁宽 ps/args/cmdline/environ/pgrep，只查已知 PID 安全字段。私钥/凭据不读不搜不复制不打印，禁止真实签名/提交/部署/生产锁或服务操作。禁止三级再次转派。

# T410：v3.1e 公开 unsigned calldata 事后验算记录增量

## 授权、依赖与范围
- 来源：一级 T1I 2026-10-16T08:11Z 裁（ops/c2/liq/INBOX.md），承接 REPORT-T407 字段缺口；是独立 v3.1e，不并入一级作者在途 v3.1d。
- 当前状态 **SPEC_READY_WAIT_V31D_ACCEPT_AND_FROZEN_SHA**。现在不得起代码执行器、复制在途源码或改 v3.1d ROOT。只有一级接收 v3.1d 后，二级才在新唯一 worktree/AMD ROOT 派码，并在单独 BASELINE-RECEIPT.json 实填源 ROOT、接收裁定、源全清单 SHA、实际源码/原语/encoder/layout/universe/schema/binary SHA 与具体允许改动文件。未填完即拒启动；不得拿 v3.1c 或变动 HEAD 代替。
- 执行器：新 codex exec / gpt-6-luna / effort xhigh，从第二档第1次起；一级只读审 diff 与测试原件。按执行器阶梯 v3 计次；任何权限拒绝不换执行器绕过。总并发≤4，不抢在途任务。
- 仅添加影子研究记录、公开 unsigned calldata 与 POSTHOC 字段；不实现 signer/submit/实时资金路径，不调整报价/税闸/利润帽/路线/REVM状态/nonce/额度令牌/STOP/签名意图。公开 calldata 与签名交易是不同类型，类型接口只接冻结 encoder 的 unsigned bytes。
- 所有构建/回放/bench 仅 AMD /data2 新目录，nice10、-j2、单进程≤4GiB、新磁盘≤8GiB；Mac仅轻文件<300MiB。0外连、socket守卫/strace证明；只读使用已有缓存与固定fixture，不发新RPC、不连feed/8548/官方服务，不在实盘机/节点机编译、启动或探测。部署/重启影子仍须另过预检与一级批准。

## 问题与冻结前例
T395 冻结 encoder 已能历史900B向量往返，但 strict adapter 仍取历史 RPC 的 calls[6]，并非自然影子入口。v3.1c 自然候选含 route/amount/头，缺逐腿 prefix out/minOut 与 cd0 hash；最终 would-send 才有 final hash/len，首跑 would0，不能编出不存在的 final calldata。v3.1e 须保留“未构造/未记录/记录丢失”三种区别，记录构造当刻的真实输入，不能事后用更新池态重报价伪装原始证明。v3.1c 样本与旧工具仅回归输入，不作为本轮代码基线。

## 记录合同（schema_version = g2-unsigned-posthoc.v1）
一次运行独占的新 evidence 目录，schema header 固定以下 run/source 信息并 SHA 绑定。单事件引用该 header SHA；不得在每条里反复扫描目录。

| 字段组 | 必填内容及来源 |
| --- | --- |
| run 来源 | run_id、binary/source manifest SHA、实际构建 profile=release、冻结 encoder 源 SHA、runtime SHA、universe/evidence/layout/config SHA、链4663、记录 schema、记录功能启停与预算 |
| 事件定位 | event_id（run+节点输入序号+块hash+candidate序号，不靠时间去重）、原候选/节点事件的同一引用ID、cd0/final phase、event_seq、构造时 wall/mono ns、后续原 journal 文件/行关联方式；不为写证据阻塞热路径获取最终磁盘行号 |
| 状态与执行语义 | state_block_number/hash/parent_hash、输入头 timestamp/baseFee、execution_env block_number/timestamp/baseFee、caller/from 与 executor/to（只地址）、value=0、真实 runtime SHA、state_mode=POST_BLOCK 或 PREFIX；PREFIX 才可带 prefix_count/txhash序列与原证明引用，禁止把 N末态说成 N前缀或 N+1真实状态 |
| 路线完整字段 | 2–4 legs 顺序、venue、pool、poolKey 原字节、tokenIn/tokenOut、zeroForOne、fee 的值/单位/配置来源、sqrtPriceLimitX96、每腿 minOut；独立保留 prefix_quote_outputs[] 与 quote_input_amounts[]（只记录原计算实值，不新增报价）；token_quote、amount_in、local final_out/gross |
| calldata 实值 | 公开 unsigned calldata_hex（0x偶数十六进制）、字节数、SHA256、selector；cd0=minProfit1 与 final=已算gas+边际分别记录各自真正 bytes 与 hash；记录冻结编码器已实际使用的 minProfit/deadline/maxBlock，不从当前全局变量再算 |
| 模拟与风控上下文 | 本次 gas_used/估算来源/倍率/gasLimit/maxFee/baseFee/wei cost floor/安全margin及其单位（仅实际已算字段）、模拟 status/revert、税证引用、研究 eligibility、candidate outcome；未算或不可知写 null+reason，不以0冒已知 |
| 完整性 | 该事件关联的原 would-send calldata hash/len（若原来有）必须与公开字节完全同；cd0/final 分 phase 不互相冒用；writer记录的line SHA由独立run清单收录作为外部锚，不依赖记录自报 expected_sha；parent_record/event_id+phase 唯一 |

- cd0 在原编码器完成 unsigned bytes、调用 REVM 之前捕获；不改变传给 REVM 的 bytes。final 仅在原路径真正构造时捕获；MIN_OUT或税闸提前拒导致未构造 final 时，只记 final_status=NOT_CONSTRUCTED 与具体原因，不能拿 cd0 充 final。
- 本规格不发明“模拟成功=上链成交”。顶层回滚，内部 transfer 或成功子调用均不得写成 realized profit；与 T409 的回滚负例保持一致。
- 现有字段由原程序未持有时，先列字段与源码位置交二级/一级定，不为补记录发额外RPC，不为凑字段改变策略/模拟。writer可写 META/UNKNOWN，不更改业务判决。
- 明确禁止签名交易 RLP/rawTransaction/signature/r/s/v/private key/key path内容/钱包密钥缓冲/鉴权header/env或任意“完整tx对象”进入队列/日志。schema只允许以上已定义字段；拒未知字段。调用接口使用 UnsignedCalldataEvidence 明确类型，不能接受任意 signed transaction Vec 或 Debug dump。

## 热路径与资源有界
1. 现有业务计算和签名意图不变。热路径只进行有界快照移动/try_send；不得在其中 JSON/hex 编码、额外hash、文件 I/O、锁等待、fsync/fdatasync、网络、spawn线程/进程或重报价。不持有/传递可变引擎引用；公开 unsigned bytes可移动/Arc引用已生成的不可变有界缓冲。
2. 单个 calldata≤8192B，legs≤4，单事件 payload≤16384B；上下文数组与字符串逐项限定。队列固定256条，上限4MiB payload；writer单线程、总新增工作内存≤32MiB。超大/队列满只累加 OVERSIZE/QUEUE_FULL_DROP 并标该事件 proof_unavailable，不阻塞，不回退无界队列，不更改策略判决或签名意图，不拿缺证记录计可成交收益。
3. 热路径外 writer 做hex/JSON/hash与严格schema校验，写新64MiB滚段（create_new，文件名run+单调seq，不覆盖）；每run硬帽512MiB，触帽只停本证据sink并持久化/可观测 DISK_CAP/DISABLED 原因，影子业务按原合同运行。旧研究 journal/监护不替换。writer每秒有界刷新，不新增广播意图同步；已审“广播前恰1次fdatasync”绝不增加/减少/移位。
4. 指标追加到已有只读观察通道或独立 bounded metrics：enqueued/written/queue_full/oversize/io_error/disk_cap/current_depth/high_watermark/bytes_written；计数饱和保护，不能静默丢失。写盘失败停sink，不在热路径重试；signal/退出仅有限排空，最多2s，剩余 lost_on_shutdown 记实，禁止无期限join。
5. 不在序列化后按长度截断 JSON/hex；超限整条拒收。段切换/进程重启不能复用文件或重置已有证据计数后冒称无损；新run新目录。超限/缺失说明写到最终 summary；崩溃不保证未落盘证据完整，不能把缺证写成0。

## 交付与验收（一级只读审）
A. diff仅记录模块与必要接线/测试/文档；明确列出 v3.1d 接收源 SHA 与新 SHA。签名/提交/账本/意图/预算/税闸/业务 calldata 构造模块 SHA 必须全同，若只为接线需改所在主文件，提供AST/差异证据证明业务分支未动，不写“全部原语未变”却漏主文件漂移。
B. 至少1个真实缓存路线样本（原公共unsigned calldata/冻结runtime来源SHA）逐字段与原bytes核对；同冻结 encoder 从新记录重建cd0/final，分别hash+长度+每字节一致；独立自然record适配器按event_id+phase引用，不允许固定历史 calls[6]。final未构造的MIN_OUT样本必须拒绝final验证而可保留cd0诊断。
C. 反例全部运行真实同路径：任一minProfit/maxBlock/deadline/poolKey/minOut/方向/token序/amount篡改→不绑定；cd0/final调包→拒；错phase/错run/错块hash/错源manifest/错长度/奇数hex→拒；signedtx误传入接口必须编译期不可接或运行严格schema拒；顶层回滚不计成交；原字段缺失不补猜。
D. 有界负例：满256队列/超8192B calldata/超16384B envelope/慢writer/只读磁盘/512MiB帽/64MiB滚段/create_new冲突/写失败/退出2s排空。测试用注入小cap加实际边界参数检查，明确不是实际写512MiB；临时目录只建不删。证明观察队列满/写失败前后业务判决、unsigned calldata、意图/同步调用次数不变。
E. 仅release，同固定缓存事件、相同profile/常驻条件做 recording off/on A/B（各≥1000事件，含重块与MIN_OUT）；给热路径 capture/enqueue ns 的p50/p99、候选到submit_begin桩合同原指标、整体CPU/RSS与writer延迟/丢数。建议新增capture p99≤50us；超界不偷省字段/不把阈值当用户已批准，报一级裁。原≤10ms CPU合同/端到端20ms及格5ms目标不变，离线不能冒填9642到达/真实排序器RTT。
F. 提供原命令 stdout/stderr/rc、构建profile、实际PID、源清单/输入证据/新段与清单SHA、网络strace(AF_INET=0，必要本机UDS另列)、key读取0证据。原v3.1d tests与影子回环回归真实重跑，安全机械替换只在新副本留patch。没有真实自然事件时明确“缓存记录回放组件PASS/实时未测”，不伪造would-send或收益。
G. 不在本单启动生产影子、不读key、不签不发。交付[ESCALATE]二级→一级只读审diff/原件，接受后再走下一轮预检与批准起跑。ROOT全量保留，发现额外资金/业务改动立即停止交回，不能顺手修。

## 派码入口（待条件满足后由二级实填，不是可执行命令）
- 当前不生成实际PID或写“已派”。独立新BASELINE-RECEIPT.json须含 v3.1d一级ACCEPT出处、源ROOT与manifest SHA、compiler/lock/toolchain冻结引用、新WT/AMDROOT/完整允许文件列表、资源限制、实际派单spec SHA与第几次。未接受/未冻结任一项缺则保持WAIT_DEPENDENCY。
- 正式执行：codex exec，model=gpt-6-luna，model_reasoning_effort=xhigh；语法沿现行受控supervisor，key不进命令行。新ROOT写入，原ROOT只读。完成后一级只读A类审，不让作者自判ACCEPT。
