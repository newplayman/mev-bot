禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建；新路径只建不删，临时用mkdtemp保留；禁宽ps/cmdline/environ，仅已知PID安全字段；禁网络/SSH/HTTP/socket外连，禁读key、签发、生产账本读写、获取生产锁、生产启停；不得改AGENTS。

你是非作者独审，不是修码作者。model gpt-6-luna effort xhigh，独立新会话，不得使用作者01a13b70-334d-7e31-b459-41195823c178身份。本单已经授权要实际执行，20min先交检查点。你只读候选源码，写独审证据到 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-20261016T100105Z，不修候选/不写真实发送代码。必要测试在OUT的新唯一路径副本跑，测试合成key/假服务，不留签名原文。

目标：用户本人在t2-liq贴新授权v3并选A后，T436作者已交，审核A材料转换与最窄native_wei未提交终态，含完整增量diff与全套回归。独审代码结论和生产材料/追加入口准入分开，缺证UNKNOWN不可伪PASS。
冻结候选 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-t273-nonsubmitted-checksum-20261016T094022Z
旧基线 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-t361-negative-ni-20261016T060000Z
授权原文 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t428-smoke-new-scope-user-choice-20261016T091600Z/USER-CHOICE-DRAFT-v3.txt SHA190ef2aeee36d6095b0c6ae5fb946de9bd030b550b22df80d6c2f618eda9232f
作者交付 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/REPORT-T436.md；SOURCE-MANIFEST-T045-FINAL.json SHA48777478dac064b3d1bb80d0d2f38cca37efd356400fd1b12f7b5ce57c835c70(91项)
native25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302；deployment inputs4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf。

必须实际核验并产可复现原件：
1 授权scope：A只改deployment contract_address大小写为0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE；签名/提交/early_smoke/create_entrypoint/native_ledger_rebuild/合约与其他闸原SHA不变。native+freeze/config pin/tests新增可按授权审。freeze91SHA逐核；材料除地址外字段/字节差异写实。
2 native _load()/append_not_submitted 全文审，仅rid rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb nonce319 reserve9360000000000可解除；seq0..4字节不改/哈希链保留，next_nonce319，实际fee0，envelope70145101650000保持，不能settle冒充/全局清unknown/不推进nonce。必须production wallet锁token，普通append不能绕；篡改、已上链、重复、余额/nonce变化、其他unknown仍拒。用真实账本保存夹具只在临时副本测试，不碰生产。
3 重跑新增6与全118原始stdout/stderr/exit；查测试名是否覆盖真实链副本/重复/tamper/movedartifact/余额nonce变化/合成key小写拒+checksum过，追加负例不得取真实key。可以新增只读反例测试但不能改候选。
4 T1J预审四点逐条回答，明确哪里是代码保证哪里是runbook前提：
 a 同轮对账必须生产持锁后新做(snapshot_utc晚于取锁)，旧09:09:39夹具不可生产复用；代码若不验新鲜度须披露，生产追加runbook强制并给确切字段要求。
 b _load永久依赖artifact绝对路径，生产应账本旁专用 evidence目录0400/0500不移动不覆盖；离线实测删/挪/改证据拒绝(禁止删，用新路径/复制与修改新副本构造缺席)，新readonly必须证明重读可载。
 c 旧native读者会LEDGER_EVENT_UNKNOWN；本线minimal sender/POSTHOC/跨sender以后须pin25c5...或后经审新SHA，不伪称已生产迁移。
 d 当前追加入口未交：查是否有进入SOURCE清单的确切command/script。不得自行写或执行生产追加入口；若缺，将'生产追加资格BLOCKED'单列交一级，由其组织作者补入冻结再审，不以伪脚本宣称齐。
5 18键从本候选 early_smoke.main真实绑定算法重新算(现4材料中gas/asset/cross沿T412，deployment换本candidate inputs新版)，不得复用旧eb31cef8/a8fb8083/qual63f90a7e；输出EXPECTED-BINDINGS-CANDIDATE.json及每键来源+SHA。旧材料绝对目录 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-final-materials-t412-20261016T082557Z/materials 。按实际GasPlan静态源算法核。任何字段暂缺写pending原因，不造签名/未存在文件。

产物 review.json(ACCEPT/REJECT/PARTIAL各scope明确)、REPORT.md、SOURCE-DIFF.json、MANIFEST-CHECK.json、EXPECTED-BINDINGS-CANDIDATE.json、tests原输出exit、negative-examples.json及证据SHA清单。review写真实模型/effort、本会话UUID若不知UNKNOWN，OS PID由派单dispatch给出(别拿脚本PID当模型)；记录非作者身份。独审原件未来由C2打包真实git provenance。0 RPC/0 key/0签发，不向t2/一级发指令，交回即可。若产物缺口/时间不足，先交确切已证部分与阻断，不只出计划。
