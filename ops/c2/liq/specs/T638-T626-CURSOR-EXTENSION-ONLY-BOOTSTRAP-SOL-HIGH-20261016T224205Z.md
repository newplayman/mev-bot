# T638 T1K明确授权：T626基线cursor + 一次性arb扩展bootstrap离线实现

执行器 gpt-6.1-sol / high（用户按复杂资金入口/时序指定）。无人值守直接落实实物和离线测试，不只给计划，不另派模型。作者不是独自在仓库，所有产物隔离新ROOT，不回退他人/旧件；不commit，不改TASKS/主仓报告。
OUT: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t638-t626-cursor-extension-bootstrap-sol-high-20261016T224205Z/evidence
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t638-t626-cursor-extension-bootstrap-sol-high-20261016T224205Z/tmp
基线是已采纳T626组件，不是回退R8/T595原版：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t631-t626-three-file-component-intake-20261016T220128Z/candidate
清单/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t631-t626-three-file-component-intake-20261016T220128Z/originals/SOURCE-MANIFEST-T626.json SHA be0837d850d4455b1bd6753ab4371083ad3f913601457582311a8547088a0f80；63文件/9pin一致；T626 F001不覆盖settled_rollback、正式ABI venue2拒必须保留。复用该清单逐文件复制新candidate，禁止复制旧pytest/cache/巨型生成物。设计旁证T637(ART489f7e6c4d816a7b4600ab8d9a5416e44a057551)仅说明，不是执行许可；下面T1K新裁决优先。

**本轮只离线实现/fixture/127/UDS。0生产执行/启停/布包/SSH/RPC，0真key/签名/提交/生产钱包锁/生产native或扩展写。** 若需网络测试只本机127/UDS合成服务，拒外网socket；不读取真实signer文件。临时物只外置盘，禁止删除任何旧/他人文件。

## 1 变更边界（最多3源测试文件）
只能修改candidate/src/r7_batch.py、新增candidate/src/r7_extension_bootstrap_once.py、新增candidate/src/test_t638_startup_bootstrap.py。所有测试/harness置第三文件，数据夹具/报告/JSON策略/manifest可另文件但不能藏额外程序。其余62基线文件包括arb_runtime_adapter.py/record_inputs.py/tax_scope.py/decoder不变；所有9pins逐SHA不变，native_wei62241a8a、所有帽/nonce预算/签名提交/回执熔断/300ms/税接口不动。
签名相关primitive不改，不替换实现，不把现有税/RPC资格阻断隐藏。可以真实main入口用process-local fixture/127RPC服务和零key signer counter，不能通过mock掉待测main/cursor/bootstrap主体证明通过。

## 2 bootstrap：只建扩展，一次O_EXCL，无最终资金终审循环
只读已存在native：冻结NativeWeiLedger._load（通过现verify_native_ledger）核11行b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a/完整attempt history/next_nonce320；从已有批准钱包锁持同一锁，在锁内现取chainID/latest/pending=原生next_nonce=320，核身份/窗口/STOP/同轮来源不漂移后，调用**已有ArbExtensionLedger.initialize**(config,native_state,attempts,lock,bundle,test_only_fixture=False)一次O_CREAT|O_EXCL|O_NOFOLLOW创建新的arb扩展genesis，绑定nativeSHA/next_nonce320及历史SHA。
禁止NativeWeiLedger.initialize/BootstrapProof/native重建/daily_proof，不能将缺native当空/创建原生，不能缺扩展自动在每次batch初始化。扩展已存在（含symlink）/nonce latest!=pending/native下一nonce不符/历史缺失不完整/源变更/未知pending/STOP均拒，失败不重试/覆盖/删除/清账。钱包锁必须既有regular/NOFOLLOW/dev-inode一致；新扩展父目录需已批准存在，不自动建生产目录/钱包锁。
**先消循环：初始化入口只要求独立genesis-only代码/配置专项审准+已贴R7权限自核，不硬等最终资金ACCEPT；后者依真实readonly，不能互相依赖。** genesis-only审准必须机器核正式专项record/来源/绑定（代码、配置、native/history及schema许可、R7原文SHA等），不能只信自造verdict/allow_schema_create字符串，不复用某fixture标签作实际权限。利用现审计/来源核函数，若3文件限制下不能复用，明确缺口，不造生产可达。
 genesis-only record绝不能授权key/sign/send/LIVE，不允许以该record通过sender最终资金终审；bootstrap CLI不得含live/send模式或实例化signer/submit。R7原文/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t560-batch-auth-r7-paste-final-20261016T181008Z/USER-AUTH-FINAL.txt SHA7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e；已贴事实由T2依据其窗口原文自核。实际生产是否可终审前初始化仍交T2自核，本轮从不执行。
 readonly可走数据流程，但RO_SYNTHETIC_GENESIS/fixture/新建RO genesis明确标签，不得冒“生产副本SHA一致”；若称实际生产副本必须来自已存在真实扩展逐字拷贝并核同，缺生产则NOT_AVAILABLE，不伪造。

现实际调用链（只读核实）：runtime.load_config249/load_evidence_bundle444；verify_native_ledger625→nw.NativeWeiLedger._load639(allow_pending=True)→verify_attempt_history540→terminal检查；WalletLock1073；_validate_approval_matches_ledger1634；ArbExtensionLedger.initialize806（已有锁/终态/schema许可/O_EXCL/fsync）；后续_verify_extension1643→extension.load，不隐式initialize。已有initialize本身不做链nonce读，正式新wrapper必须锁内补，不冒它已完整。

## 3 cursor：冻结生成器与有限策略，运行时动态前缀与同FD消费
不预先人工审未来offset/recordSHA/mono/prefix然后等最终ART，不把未来动态值塞最终ART。最终ART只冻结经审生成器代码、有限byte/line/time政策、producer路径/run/clock校验规则；运行时结果append入各自out审计。
readiness后一次O_RDONLY|O_NOFOLLOW打开真实NODESTATE文件，fstat regular，path/fd dev-inode核同。**同一FD贯穿扫描、完整LF前缀交接和后续消费**；不是用helper找offset再主路径重开文件。按有限bytes/lines/elapsed策略追到当次完整LF前缀，正确处理并发append/尾部半行，不无界追随新流；超界/截断/换inode/坏行/时钟异常拒。
记录dev/inode/run/boot/原mono/prefixSHA/offset/完整行界/总计及would-send排除计数。原mono是producer原字段与接收原CLOCK_MONOTONIC明确分列，不创造假producer timestamp；不能改任一record。启动以前行只**PRE_ADMISSION_UNATTEMPTED**，不写settled/consumed/submitted、不计20提交；这些仅cursor审计，不写资金事件。
之后同FD新行依原producer boot/构造mono核，构造→签前所有准备/锁等待仍300ms。延迟落盘旧record不得改时钟，不自动重造cursor跳过超时候选。并发append/完整LF和半行需可重现测试，不把半行截断/丢弃后当新边界。策略常量或静态policy文件须审定且readonly/live一致；不存在/不合法不默认放宽。
 **readonly/live正式argv仅mode/output/extension-ledger/wallet-lock四差**（对应用户mode/out/ledger/lock），其他argv逐字同，新增策略静态参数也必须同，不能加只用于live的新动态cursor值参数。动态审计仅进入各自唯一out。保留旧r7参数含义，不通过改config schema/tax interface绕新要求。

## 4 20次提交立即结束 + 保留全部资金语义
正式batch达第20次submit_started且该次按原路径收尾/UNKNOWN后必须结束，不等第21候选出现才触帽。计数取现已审扩展账本/Coordinator权威状态，含本轮既有闭环尝试；不能靠进程内成功次数/候选数/前置拒绝计20，也不重置既有累计。第20笔rollback正常保留status与R2熔断，UNKNOWN照一次停；不改预算/签发/回执规则，不写假settled。测试源只给20个candidate而永无21个时，真实main必须自然返回，不额外reserve/key/submit。

## 5 必须实际离线测试/交付
测试真实main旧prefix→新鲜NODESTATE候选（原事件公开格式可以/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/t598-r2-cutover-20261016T2107Z/would-send-captures-002/event-line-3032-sha256-41edcf124a6a0ca074645ec4d1f4166de56aefdeed86080e959e9beba9af0011.jsonl作数据型参考，liveclock实际合成测试须标清fixture），同时量化排除前缀/不计20/不改构造mono。
至少：并发append/半行LF边界/有限byte-line-time超界/换inode/截断/坏行/boot变更/mono未来或过300ms拒/无自动重cursor；genesis-only不等资金终审但不能授权live/sign；缺native/扩展已存在/nonce不等/未知历史/STOP拒；双进程实际O_EXCL争用最多一次新扩展成功且原native不变；0key/sign/submit计数；RO synthetic明确非生产副本；20提交后停止无21等待。正式prod配置路径正负例和fixture标志不得相混。
命令/fixture可用127/UDS，真实外网socket禁止；测试只有新ROOT产物。必要旧T626 3项回归/F001/V2拒与9pins复核。保留所有失败stdout/stderr/rc不删改；测试临时文件建议mkdtemp保留避免误删他人。
交付：3文件完整diff、复制源映射/全SHA/pins、独立专项recordschema/信任绑定设计、真实argv候选及四差机械对照、cursor策略schema与有界值、bootstrap实际调用链、离线原始命令stdout/stderr/rc、MANIFEST、REPORT-T638.md。任何环未实现/只fixture可达如实NOT_READY，不用全绿测试冒全链ACCEPT。先非作者审再交T1，任何布包/运行另批。每次工具输出<=200行/12KB，仅相关路径。
