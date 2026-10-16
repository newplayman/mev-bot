# 新RID终态追加专项审：锁内同轮只读对账计划

此为交T1J审查的计划；C2未取锁、未运行入口、未写生产账本。现有18键只有独审角色ACCEPT，尚无本轮level1/专项审/最终终审，不构成生产执行许可。用户授权原文T468（20c59b83/strip765ec6af）已由T1J11:31确认t2本人贴入，不扩大范围、不新增冒烟次数。

1. 经T1J专项审后，仅t2按原文自核使用冻结candidate的main()入口；禁止直接import append_once、更换lock_factory、RPC对象、STOP对象或路径。入口本体SHA d42acd0b3154da38c7f2c8a45a81cd56c49150f8a82afc9c69ac6ac063224021；最终manifest62c066c2/410。不得借本计划先执行。
2. 入口固定获取 /home/ubuntu/ohio_research/probe-wallet.lock（nw.WalletLock）并全过程持有。取得锁后，依序核生产路径/_rpc身份/默认STOP对象身份；STOP联合状态须CLEAR；固定生产账本SHA a479103bbaaef568ad4f69d09e2cd47f2a420445f2f66a3efea8dd619a7495de；live-out两文件缺席；8行状态与唯一目标RID；固定失败原件89c1e146。全部通过才准新建一次专用证据目录并发4个只读RPC。任一STOP/UNKNOWN/漂移/已存在目录/失败原件不符即停，不绕过、不重试。
3. live-out=/home/ubuntu/ohio_research/rh-smoke-ready-20261016T110531Z/execution/live-out-001，必须以lstat确认 final-sign-gate.json、submit-audit.jsonl 都缺席，不用旧stdout的key_read=false。原失败实际 signer_constructed/key_read_state=true，signing_invoked/signed_transaction_returned=false，0提交。失败原件为冻结包 input-fixture/t464-live-rpc42/verification/T464-live.stdout，SHA89c1e146a7ceba7018bce1789c7e10e5dd43c5eb122b235a435c44de8a399eea。
4. 同一flock内按固定_rpc依次 eth_chainId([])=0x1237、eth_getTransactionCount(EOA,latest)=319、同pending=319、eth_getBalance(EOA,latest)=1798090000727195 wei。EOA=0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a。端点只 http://172.31.20.134:8547。保留每次request/原response/HTTP状态/id/SHA和captured_utc、lock_acquired_utc/mono，强制captured晚于取锁。任何不符/读失败/出现上链或提交痕迹即停，不追加。
5. 固定新证据目录=/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence-t472-final-sign-boundary。0400原件/0500目录永久保留；旧seq5证据目录原样不得改删。只针对 rh-smoke-26553611c0af462da7698afc7af0ae60 预留9454536000000，追加seq8 not_submitted一次，fee=0、nonce仍319、累计实费70145101650000、旧0..7字节及hash链不改。入口内部追加前再次核账本与live-out缺席，不用generic settle、不清其它UNKNOWN。
6. 专项审通过并追加后，先由一级核9行状态与永久证据，再组完整新双角色qualification/真实ART对象/新gas4cad/当日proof。重新做实盘机同CLI readonly全路径+key仅stat，再交T1J逐SHA终审。readonly/live只许mode/out/ledger/lock四项差异，五输入SHA相同；下一步命令待角色齐后另报，不复用旧readonly/gate5。只有用户原文与所有自闸满足时才由t2决定那1次smoke，C2不下执行指令。
7. bootstrap 2026-10-17T00:00Z到期，届时流程未完必须重做当日proof/readonly/终审。现信封窗至2026-10-21T19:38:20Z，SMOKE≤3e13 wei，日/累计/底线/熔断/单路由全部不变。账本此次释放不增加额度或重置累计。
