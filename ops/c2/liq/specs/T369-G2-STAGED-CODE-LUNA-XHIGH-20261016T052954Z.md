首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不做真实签名/发送/部署（既有离线测试仅可用合成测试key）不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：codex exec gpt-6-luna effort xhigh；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。



# T369 G2 Stage D four modules implementation
执行器codex exec gpt-6-luna xhigh；sign/send代码直接第二档第1次。本单是实现，不是独审；须实际写码+测试，禁止只出计划/请审阅再退出。不转派其他模型。仅新ROOT/AMD_ROOT可写。
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-stage-d-luna-20261016T052954Z/evidence-20261016T052954Z
AMD_ROOT=/data2/liq-g2-staged-luna-20261016T052954Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/stage-d-luna-20261016T052954Z
权限：一级2026-10-16T05:50Z D-SPEC=ACCEPT+A1–A5，准现在四模块并行开工；只代码+离线合同，0官方连接/0真实key/0真实签名发送/0部署，不在实盘或节点机编译/跑agent。所有临时/构建都在AMD/data2新目录nice10/RSS≤4GiB/-j2、总本单新产物≤8GiB；Mac只轻量编辑<300MB。实际测试仅UDS/127.0.0.1, strace证明无其他AF_INET目标。SSH仅d3-111-claude拷贝已批准baseline与publiccache；不读credentials、不改AGENTS/agy2/生产runner/锁/STOP，禁止任何官方feed/RPC/8548/9642连接。

## 基线必须先冻并显式处理ABI差异
BASE_S=/data2/liq-g2-s-20261015T190010Z/t3-sonnet-fix1-20261015T210556Z，MANIFEST.json SHA375269127eabe1d84d7c1aeeec705853d8ce0b8900dc721809cb892fb7852482。源码在src-copy/worktree(含rh_preexec/rh_quote/rh_core/rh_hotpath/rust_fastpath等path deps)，全ROOT只读。先保留baseline MANIFEST+实际全源SHA+Cargo.lock到新AMD_ROOT，不复制target大目录，不覆盖任何旧源。
根实核S源rh_preexec/src/g2_stage_a_runtime.rs当前4318178eede9d83577fba0e12b5c1c15a291527609e4044b4f3d67a1e910c633，而一级提到6562f431是后续已批准aarch64 ABI修版。二者根diff仅:354 statfs声明 *const i8 → *const std::ffi::c_char。已审ABI版本可从只读/data2/liq-g2-stagec-v3-nodestate-20261016T0234Z/src-copy/worktree/rh_preexec/src/g2_stage_a_runtime.rs取，SHA6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14。新候选从S基线复制，显式叠这1行已审ABI补丁，保存S原manifest与ABI overlay diff/来源SHA，再开始D改动；不偷偷声称S原manifest已经6562，不用其它C/v3.1代码替代基线。
原rh_preexec/Cargo.lock SHAba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631，已有rustls0.23.45/reqwest0.12.28/tokio-rustls0.26.6/webpki-roots缓存。尽量lock不变，缺缓存/新增依赖列出不下载。读已有publiccargo registry，若工具需写缓存放新ROOT cache，禁止回写冻结源码/原target。cargo test --offline --locked --release -j2，新CARGO_TARGET_DIR；不在/home/data写新产物。
绝不触 /data2/liq-g2-stagec-v31-universe-20261016T0324Z/ 或其他v3.1b作者ROOT，禁止读其在途源码充基线。集成明确WAIT_V31B_ACCEPT，先提供接口schema/diff/离线合同四模块。

## 一级A1–A5（必须逐项落地并在报告给代码位置/测试）
A1 长连接保温：官方真实idle timeout UNKNOWN；离线TLS假服务验证idle-close→重建计数入同hostbudget；默认不保温。若提供可选eth_chainId保温，默认off，冻结interval≥20s，计同账本request预算且与submit分开；无新候选不准无限空连重试。真实idle、TLS握手RTT留首次用户授权后测，不用loopback冒充实网。
A2 钱包锁：生产整个sender生命周期须持 `/home/ubuntu/ohio_research/probe-wallet.lock` LOCK_EX|LOCK_NB，与CREATE/SMOKE同一路径，并读写同一跨sender账本；拿锁失败0提交，不换路径/不杀占锁进程。实现配置逐字核生产路径清单；离线测试只用你新ROOT模拟镜像路径并显式test-only构建，绝不能实际获取生产锁或改变生产账本。生产默认路径不得落testfixtures/tmp。跨sender文件schema/路径须从既审生产规则只读定位，不猜；实在缺路径则生产构造fail-closed并列清单，离线合同不伪称生产整链通过。
A3 release常驻候选→submit_begin p50≤1ms/p99≤2ms为验收，≤10ms仅硬失败线；含校验/读synthetickey/签名恢复/恰1fdatasync。不把refresh RPC/队列/本地TLS handshake藏成0；暖/冷分别，基准n≥1000先起20事件功能样本。fdatasync单列AMD设备/FS/mount,p50/p99；生产盘场地UNKNOWN，本单不去实盘测；若已测p99>2ms如实报c2/一级，不删同步不“优化”异步。
A4 每候选签前闸后才读key，离线只64–67B synthetic key文件(0600)测热/冷读取耗时原样本；禁止接触真实probe_key。无法证明冷cache就UNKNOWN，不写drop_caches。任一档>0.2ms交启动常驻零化内存对比提案，不能自行改为常驻真key。签名/rawtx/request buffer内存零化，原文禁进stdout/log/intent/测试快照；synthetic测试也只记hash/length/公钥/txhash。
A5 窗口2026-10-21T19:38:20Z到期，报告给离线合同→非作者A类审→实盘readonly里程碑ETA/剩余依赖；预计赶不上时最晚2026-10-20T19:38:20Z前升级一级起草新窗口，禁止缩验收或自动延期。

## 具体代码交付
四模块(同一作者同ROOT)：(1)real TLS transport，使用已锁rustls真实证书/SNI校验/TCP_NODELAY+一次application write_all；(2)主机连接账本+wallet跨sender互斥+额度令牌O(1)绑定/单在途；(3)紧凑本地intent恰好1次fdatasync、crash恢复只对账无重发；(4)Rust receipt首读/有界null轮询+状态与gas审计。沿既审StageAWorker/BudgetToken/SharedHostLedger等设计，不开新资金面、不改日帽1e15/累计2e15/floor4e14、value0/chain4663/实际runtimeadc63869/合约0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe。D默认unarmed/test-only，能写真实适配器但不实际调用外部端点。旧LoopbackConnection不要直接改成公网通用从而shadow误发送。
完整已审规格如下，A1–A5更严处优先；其中建议API/timeout是待绑定接口，不能为图通过删掉。
# T366：G2 阶段 D 真实提交适配器规格（待一级审）

本稿只写规格、0 外连、0 key、0 签名、0 提交、0 部署；不是生产授权。未通过真实合约 calldata、报价准确度及完整 swap 税证据闸前，仍为 shadow。本步不声称快线可营利或端到端已通过。

## 1. 范围与基线

用户已定 RH 竞争热路径全部 Rust（接收→发现→签名→提交→回执首读）；Python 仅异步对账，不能在发送前同步参与。阶段 D 将 G2-S 的回环提交桩换为单一路由真实 TLS 适配器，不扩环路、合约、资产、额度或授权窗口。

参考冻结组件：AMD `/data2/liq-g2-stagec-v3-nodestate-20261016T0234Z/src-copy/worktree/rh_preexec/src/g2_stage_a_runtime.rs`，SHA256 `6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14`。本线已只读核 SHA 与接口。旧 `g2_stage_a_impl.rs` 是历史实现，不作为钱路径基线。

真实 executor `0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe`，runtime 14231B，SHA256 `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`。该原字节码必须用于 calldata/gas 正负例；不得换重编版。

实现时另建唯一 ROOT，从获一级接收的最终 v3.1 快照复制并冻结全源 manifest、Cargo.lock、合约/runtime、ABI、候选规则、连接规则、sender 二进制与配置 SHA，再增量；当前一级在途 `/data2/liq-g2-stagec-v31-universe-20261016T0324Z/` 禁并发写，本规格不钉其尚未冻结的 SHA。接口差异须显式出 diff，禁止静默重分叉到 R8/T046。签/发代码审后由 codex luna xhigh 起；本稿不派码。

## 2. 与 G2-S 的接口与边界

沿用 `BudgetToken`、`Candidate::authorized_sha256`、`BudgetToken::authorize`、`TokenGate::accept_json`、`TokenSocket::accept_token`、`StageAWorker::{begin_candidate,persist_synced_intent,check_before_submit}` 的审计语义。现有 `submit_once(LoopbackConnection, ...)` 只为桩，不向公网开放它；新增真实传输类型必须与桩类型分离，shadow 构建/配置不能误启公网发送。

- 控制面在 0700 目录通过既有 UDS 发额度令牌；`SO_PEERCRED`/uid、boot、单调 seq、过期、EOA、chainId=4663、nonce、candidate/route/calldata/source 哈希、gas/maxFee/minProfit、日/累计可用额与余额底线逐项绑定。缺值、溢出、错版本、过期、旧 boot、重放即拒；热路径只做有界 O(1) 比较，不为候选临时读链或等 Python。
- 令牌在完整候选形成后签发，不能给未定 calldata 的通配额度；候选绑定必须含 executor、value=0、真实 runtime、金额/路线、maxBlock 与 minProfit。若旧 Candidate schema 不含目标地址等字段，新增不可变绑定字段并升 schema，所有测试及独审覆盖，不能只依赖文档约定。
- token/nonce 单在途；UNKNOWN 保留已预留最坏费与 nonce，直至只读对账证终态。不得把 UNKNOWN 当失败释放额度后再发。因在途/未续令牌放弃的候选记数。
- `RealTransport::submit_once`（建议接口，尚非已实现 API）只接已获准候选、内存签名结果及同候选的 `DurabilityEvidence`，返回结构化 `AckEvidence` 或 `Unknown/Rejected/Stopped`。传输端不能自行重签、改 fee、改 nonce、改 calldata 或换路由。
- 仅接已审的 `rh_official` 路由引用；host/port/SNI/HTTP 路径与鉴权引用由冻结配置给出，启动时与已审白名单逐字比对。不得因官方拒绝回退 eira/blockrazor/其他 RPC。配置凭据仅按安全文件引用读取，值不进参数、spec、日志。不得自行改现有 C020 配置。

## 3. 签前闸、key 与恰好一次意图同步

顺序：资格/规则与 runtime pin → token/nonce/STOP/预算/税/准确度/canonical 检查 → 最终候选与签前闸 → 读取获授权 key 到可零化内存并签名/恢复核 EOA → 紧凑意图落本地盘且恰好一次 fdatasync → 再查 STOP/令牌有效性 → 单次提交。最终签前闸前不得触 key。

费用及风险保持已贴 R2 信封的原生 wei 规则：日帽 `1e15`、168h累计帽 `2e15`、余额底线 `4e14`；arb 单笔不另设固定帽，可到剩余日帽。SMOKE 独立 `3e13`、CREATE `3e14` 不因 D 扩大。仅 value=0 零本金闪借与链上 minProfit，minProfit 单位=WETH wei，覆盖 gasLimit×maxFee+原已审 WETH 余量。maxFee≤3×有效 baseFee，priority 与气量规则从原已审方案绑定；任何缺 fee/L1 证据 UNKNOWN。D 不把 SMOKE 的头推进例外自动移给严格套利新鲜闸。

签前 feed/块状态、gas 计划与 token 都须按最终已审规则；当前报价准确度中位≤1%且无>10%未解释离群、完整 swap 税 scope 齐仍是实发前置。大于1%毛利候选单列人工复核，不默认通过。继承已贴连续回滚/日回滚 gas/UNKNOWN/净亏停止规则的精确版本与 SHA，规格不新增 USD 实时依赖或自改阈值。

意图内容仅版本、boot/event/seq、nonce、候选和待发 tx 哈希、gas/maxFee/最坏费用、规则/令牌 SHA、时间；不保存签名交易原文、key 或 RPC Authorization。默认使用已持久化存在的本地私有意图目录/预先安全建立文件，文件0600，目录0700。启动 statfs 拒绝网络/FUSE；新文件与目录项持久化策略须在启动准备完成，不能只同步文件就声称新目录项崩溃安全。意图 torn-write/截断/冲突/已存在 nonce 均拒，旧原件不覆盖。

每次真实广播前，紧凑意图记录必须恰好 **1 次 fdatasync**，禁止异步、禁止省、禁止 fsync×4；连接账本/启动预检可在热路径外持久化，单独计数。fdatasync 失败或返回未知=0 提交。签后停机/超时也保留意图供对账，不重发。key/签名字节/HTTP 请求缓冲使用可零化容器，退出/错误时零化，禁 Debug/异常转储/签名十六进制日志。只有公开 tx hash 可保留。

## 4. TLS、连接账本与提交语义

采用 Cargo.lock 中已存在且经审核的 Rust TLS/HTTP 组件；缺依赖先列清单，禁自动下载或私换 TLS 校验。校验证书链、主机名/SNI、有效期，禁 insecure/跳证书。连接启动/重建在候选热路径外完成；常驻 HTTP/1.1 keep-alive（若另选协议须重新给复用及边界证）。TCP_NODELAY 设置并核回读。

主机级共享 `SharedHostLedger`/`ConnectionLease` 使用既有唯一生产账本路径与主机标识，不能为任务/run 另建空账本绕帽；并发≤1、滚动1h新建≤6（失败握手也计入）、首败至少30s、后续至少600s。节点9642与官方提交的已审整机账本命名与预算互不冒替；提交与 feed 分开报最坏连接数，不追加官方 feed。任何4xx/Cloudflare挑战永久停，重启仍拒（标志不删）；损坏/不可读/锁失败也拒，不建替代账本。软4/硬6须按主机现有政策同时核，不以D规格放宽用户现场限制。

每候选只生成一次有界完整 HTTP JSON-RPC `eth_sendRawTransaction` 请求，唯一 id、显式 UA、Content-Length、固定路径，TCP/TLS 会话单在途无管线；编码完成后一次 application `write_all` 提交。TLS/内核短写可为同一帧继续传输，但不能重建 HTTP 请求或从头重发；报告应用调用与 syscall/TLS record 次数，不能把二者混称一次。无 HTTP redirect、代理、备用路由、自动客户端重试。

JSON-RPC ACK 必须有同 id、result 为本地签名交易的 Keccak tx hash、无 error；HTTP200仅说明收到响应，不等于上链。`already known`、nonce冲突、RPC error 都不当 ACK 成功。响应长度/读时限有界；具体生产超时须在批准配置中绑定（规格建议15s，超时不重试），不能为了20ms目标把未完成请求裁成成功。写部分字节、读EOF/timeout、HTTP5xx、坏JSON/错id/hash不等=UNKNOWN，禁重发；明确拒绝也停止发送并转只读对账。

连接在空闲或明确断开后是否可重建，只由预算/退避控制面决定；一次交易有 UNKNOWN 时全 sender 保持停发，连接恢复不能触发旧交易重发。连接账本检查需持有 lease 全生命周期，进程退出自然释放 OS锁但原记录保留；正式复启须用户/现信封自检，不能常驻自愈循环无帽。

## 5. Rust 回执首读与异步收尾

ACK 后 Rust 做首个 receipt read，读自家已批准节点；null 是尚未有回执，不能立即判 UNKNOWN 后假作失败释放 nonce。采用已审有界轮询（建议沿用300ms/最多15s，最终值须与已审信封/代码绑定），超时转 UNKNOWN，0 重发。首读延迟与首个有效回执延迟分报，不计入 submit_ack 的网络 RTT。

receipt 校验 txhash/from/to/nonce/status/blockhash/canonical，实际费用 `gasUsed×effectiveGasPrice`，gasUsedForL1 是子集不重复相加；执行器成功事件/转账/还本/余额变动与 minProfit 对账；未满足所需确认深度（沿既有15块标准）仅 INCLUDED_PENDING_FINALITY，不释放最终资金结论。reorg、余额/nonce/链上净额矛盾即 UNKNOWN+停新增。Python 对账仅异步消费公开事件，不触 key、不向热路径回传“强行放行”。

## 6. 失败场景表

| 场景 | 真实提交次数 | 行为与记录 |
| --- | --- | --- |
| 未授权、资格/18键/源码pin错、runtime错 | 0 | BLOCKED，不触key |
| token错uid/过期/重放/错nonce或候选、预算不足 | 0 | 拒绝并计原因，不续签 |
| 税/准确度/状态/canonical/收益未知或闸未过 | 0 | UNKNOWN，不以0填缺口 |
| STOP/PERMANENT_STOP、钱包锁或主机账本失败 | 0 | 停，不清锁文件、不换账本 |
| sign/recover失败、意图fdatasync失败/磁盘满 | 0 | 保留意图，内存零化，停 |
| 请求已写出后timeout/EOF/5xx/坏JSON | ≤1 | UNKNOWN，nonce/额度冻结，只读对账 |
| 4xx/403/429/Cloudflare | ≤1 | 永久停并留证，禁任何重试/路由回退 |
| JSON-RPC error或txhash/id不符 | ≤1 | 停，不冒ACK、不重发 |
| receipt null→后有receipt | 1 | 有界等待，严格canonical与实际fee核 |
| receipt超时/reorg/净亏/回滚触信封熔断 | 1 | UNKNOWN或停止，新风险=0，按信封收尾 |
| SIGKILL于签前/签后/同步后/写后未ACK | ≤1 | 复起读意图，只对账，不自动广播 |

## 7. 计时与验收

release、常驻多事件，注明CPU/机器/构建profile；不得使用每事件起进程或debug数字判CPU合同。CPU候选到submit_begin≤10ms、发现≤0.8ms不放宽；feed到我方→排序器受理≤20ms为及格/≤5ms目标。记录 ingress/decode/apply或nodestate/发现/令牌比较/签名恢复/意图write+fdatasync/submit_begin/ACK/receipt首读 全段原单调时钟；整链分位来自同一事件，不把段分位相加。

9642到达延迟缺可信上游锚则 UNKNOWN，不把node-newHeads领先中继的−0.25ms叫对官方最快对手的领先。TLS握手/冷连接与暖复用分报；逐请求submit RTT p50/p90/p99/max、失败/UNKNOWN分母、日样本量、backoff/连接账本证据。此前loopback ACK≈0.137ms仅桩，不是排序器实测。

验收顺序：
1. 新ROOT+全源/依赖/规则pin、接口schema与增量diff；冻结真实runtime编码/成功路径gas测试，不用两夹具池代表全宇宙收益。
2. 离线合成key+本机TLS假服务完整合同：证书失败、4xx永久停、错id/hash、RPCerror、分片/短写/慢ACK、连接风暴/共享账本跨进程、SIGKILL四点、原子意图与0重发。strace仅UDS/127.0.0.1，签名原文不落盘。每broadcast前fdatasync计数=1，坏条件=0次submit。
3. 非作者完整A类审（key/原子移币边界）及真实 calldata/gas/tax/准确度前置；现有合约不变量复核引用原审SHA。独立审查结论须来自真raw/命令rc，禁止硬编码结果。
4. 实盘机放冻结release二进制与配置，受控socket阻断readonly到签前；本机fdatasync/场地单独实测，未测 UNKNOWN。key仅stat按已授权范围，任何内容读取留给用户明确授权的t2执行。
5. 提交规格/原件给一级，真实端点首次连接与最小发送随用户本人t2原文，不自动将本spec或影子批准当授权。优先复用已授权RH smoke观测链路的公开原件；Python smoke RTT只作网络对照，不替代Rust TLS路径实证。真测后把首笔的RTT/receipt/余额/费/账本/全段时间与同窗影子绑定，再由用户决定扩规模。

## 8. 交付与边界

交 SOURCE/CONFIG/DEPENDENCY/CONTRACT manifests、完整diff、API/schema、默认禁止发送配置、离线原件和测试名/rc、连接账本路径引用与共享验证、fdatasync syscall证、签名数据零落盘检查、延迟原逐事件表、未知项/回滚清单。只在 AMD `/data2` 新目录 nice10/≤4GiB/-j2 编译/模拟；aarch64依已验证交叉工具链，不在节点机或实盘机编译、不碰nitro/端口/服务。禁止删除/自动TempDir清理/覆盖重建/宽ps/密钥命令行；保留原件。

本规格待一级审；尚未派阶段D实现，未改v3.1 ROOT、未连接官方端点、未做任何真实签发。


## 本单最后交付与真实输出要求
1) 先baseline freeze/独立overlay2SHA核，再新源/接口/配置/TLS fixtures/真实contract ABI绑定/不可绕过failclosed实现。源码变更只你新候选；代码中不得预写“通过”或假golden。
2) 本地TLS假服务与客户端均本任务内，合成TLS证书/私钥只在私有fixture文件生成与引用不进源码/日志。模拟badcert/SNI/expire/4xx/Cloudflare/5xx/idle close/partial write/慢ACK/错rpcid/hash/RPCerror/receipt先null后有/始终null/reorg/账本腐坏/跨进程同钱包锁与hostledger storm/异步重复nonce、SIGKILL四点(每3次)；每坏条件真实submit计数与最后钱意图检查，不能只测试纯helper替代实际runner。strace仅回环/UDS、每待发恰1 fdatasync、无真实signedbytes落盘，永久停flag重启仍拒。
3) 热延迟至少1000release常驻事件保存逐段ms原件(同一单调时钟)、失败分母、candidate to submit_begin与submit→ACK，fake ACK不是实网。冷key/冷TLS/空闲计数另表。超合同就是BLOCKED_PERF不放宽阈值。
4) README/REPORT≤60行+milestones.json+全源/依赖/配置/输入/输出SHA manifest+gitdiff+tests真实stdoutstderrreturncode+commandsJSON原始rc；至少3个真实离线请求/响应/intent绑定证。文件仅create_new/exclusive，失败轮产物保留，新轮新目录；TempDir用keep/into_path或mkdtemp不自删。原有违规测试不能运行，机械替换只你新副本保存diff，源码与原件不删不覆盖。
5) 不签真钱、不得拿本单测试当非作者审或资格ACCEPT；完成交c2核后另派非作者A类审。20min检查点，争取60min给四模块离线合同，不够先报告具体完成模块与raw，不空等/不后台假完成。最终必须说明production集成WAIT_V31B_ACCEPT以及实网RTT/真实key/生产fdatasync UNKNOWN。
