# T488 同一非作者最终62c入口delta补审（T1J13:32授权）
禁止 rm/unlink/shutil.rmtree/os.remove/os.replace/TemporaryDirectory/TempDir自动清理/覆盖重建；只追加新唯一路径，临时目录用保留式mkdtemp。禁止宽ps/cmdline/environ，已知PID仅安全字段。禁止外部网络/SSH/RPC/socket外连（socket拦截），禁止真实key/生产锁/生产账本/签名或发送；仅本地副本、合成key离线测试，不落签名字节。所有缓存/产物在外置盘。

你是原非作者审者，resume_uuid=01a14428-863f-78d0-ae17-d25a66eea116；作者UUID=01a13b70-334d-7e31-b459-41195823c178。档位codex gpt-6-luna xhigh，同session授权入口delta，不改任何原审件或候选代码。controller=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t488-smoke-final62c-same-reviewer-20261016T133705Z；actual PID以dispatch.json为准，不能借测试PID。唯一OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t488-20261016T133705Z（自行新建）。

## 1. 权威终值与范围
候选=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z。
SOURCE-MANIFEST-T045-FINAL.json=62c066c2a78dcda4c50ab4f72bc737306765cb78ad15e7edd29a2e12e445d4db，410项；closure=ea9868ac7a92edf82b80c14d09f4de99cf8594ca97f8edbc1883c9cef63baca5。
入口append_t472_final_sign_boundary_once.py=d42acd0b3154da38c7f2c8a45a81cd56c49150f8a82afc9c69ac6ac063224021；native_wei=62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59；early_smoke=9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd；create_entrypoint=ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b。
先固定新唯一快照并核全部410 SHA，结束再核原源不漂移。相对你上次 evidence-t483-20261016T125612Z/t483-final-snapshot（732d68fe）仅审作者按T1J13:28修的入口两项及对应测试delta；旧REJECT e7f2bf6d原字节保留。generic settle(0)/held=True是T1J10:20裁定旧基线限制，不在本次范围，不重开。gas代码六项ACCEPT可引用原正式证据，勿把旧overall REJECT伪改。

## 2. 入口顺序与反例（须实际复跑）
T1J13:32逐行抽核锁后顺序：生产路径/_rpc身份/STOP身份→STOP CLEAR→账本a479103b→两文件缺席→8行状态→失败原件89c1e146(=T464-live.stdout)，全部通过才mkdir+RPC。请独立核并证：
- 非test_only必须生产_rpc对象与默认STOP对象身份一致，不能注入fake RPC或替换stop_paths；CLI仍无--evidence；锁内读现轮nonce/balance/chain，captured_utc与mono晚于取锁。
- STOP或UNKNOWN/路径错/账本SHA错/文件出现/失败原件错/回调注入时，拒在mkdir、任何证据写、RPC、账本追加之前。重跑你先前STOP与非testonly注入反例（用真本地flock、保留式临时目录、无网络），明确反例测试只动本地副本，不声称未经patch的生产CLI绕过。
- 仅目标rid rh-smoke-26553611c0af462da7698afc7af0ae60，生产账本8行SHA a479103bbaaef568ad4f69d09e2cd47f2a420445f2f66a3efea8dd619a7495de、nonce319、余额1798090000727195、累计70145101650000、reserve9454536000000不变；无final-sign-gate.json与submit-audit.jsonl；失败stdout SHA89c1e146a7ceba7018bce1789c7e10e5dd43c5eb122b235a435c44de8a399eea。
- 模拟终态fee0、不消耗nonce、仅追加一次、seq0..7原字节不变，旧seq5永久证据仍能reload。历史signer_constructed/key_read=True、signing_invoked=False/signed_return=False如实。
- 跑作者最新15项及相关兼容/负例（删除调用先扫描并机械保留式替换到新副本再跑，不改候选）；沿既有42条真实raw对合成signer边界回放（0网络、0真实key）。记录每组命令/rc/stdout/stderr SHA与测试名，不能拿算式probe冒充集成回放。

## 3. 已封真实gas材料与并行元数据审
新gas材料目录=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t486-gas-material-final-20261016T132830Z/stage。
inputs/gas-plan.json=4cadf641c1e677cda1d1d9c969cf6b4f38eed19680ed82d2ab6d8520bdcc2923。
GAS组件真实ART=4711117525ec946be0349f404ba22f9d17853efa；路径ops/c2/liq/reviews/C2-SMOKE-GAS-T483-20261016T132735Z/GAS-BOUND-REVIEW.json SHA87c9624af15082e649faf8c34469b9be4aa1226f336a135d1e67fb74eba50d12，原GAS意见e2fe6e67与原overallREJECT都原字节附；wrapper是真实21491/作者/审者/dispatch/output，只封六项gas代码ACCEPT，不是overall。gas_rules对象45e5024d549a6ea08665805c6432ff3bc07fda77fab171377182ce6def6a7f8f与wei帽均未变。external CLI输入材料由18键钉，不凭空要求必须成为410源清单成员。
T487元数据独审actual50261并行，controller=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t487-gas-metadata-independent-20261016T132918Z，OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t487-gas-metadata-independent-20261016T132918Z/evidence-t487-20261016T132918Z。未交前不假定ACCEPT；你可先完成入口补审，材料审若未完单列待下游合并，不因此用旧plan。核真ART、冻结verify_review_provenance可离线PASS、原帽不变。

## 4. 交付（角色范围）
review.json/report.md/diff与原测试日志SHA清单；分列NEW_ENTRYPOINT_VERDICT、TERMINAL_EVIDENCE_VERDICT、GAS_CODE_VERDICT，并对当前候选代码+材料给ACCEPT或REJECT。下游T1J专项审/生产追加/readonly/final gate是其它角色conditions，不因其未做判PARTIAL。若有真实代码缺陷如实REJECT勿迎合。
用冻结main的18键算法（包含670–671四材料）按新62c/early9769/native62241/gas4cad/asset acf8168769045b450b83755ab3743b74d517a9a4076214fd4b421a4d0d8c782a/deployment4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf/cross afa452f2eb448962893556094949d9d99c362ae9129c39d14fafef705d3dfb1f产出18键文件。来源trusted_root文件REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md SHA908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130，count410。ART/新独审wrapper由C2交付后真实提交，禁止伪造尚未有的commit。
0联网0RPC0实钥0生产写0真实锁0发送；不改任何候选/材料/资金闸，原件永留。20min检查点后继续，发现关键阻断先报。
