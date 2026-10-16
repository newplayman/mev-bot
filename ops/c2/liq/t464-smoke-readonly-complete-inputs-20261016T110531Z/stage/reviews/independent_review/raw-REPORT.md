[DONE] T458 | independent_review 角色范围终稿：ACCEPT

审查时间：2026-10-16T10:45:59Z。角色：非作者独立审查；model gpt-6-luna / effort xhigh；reviewer/session UUID `01a14428-863f-78d0-ae17-d25a66eea116`；作者UUID `01a13b70-334d-7e31-b459-41195823c178`。T458当前dispatch OS PID未提供，记为UNKNOWN；上轮PID 60913于2026-10-16T10:39:14Z以exit 0退出，来自本单用户提供的dispatch状态，不是本次脚本PID。

## 裁决

**independent_review终态：ACCEPT**，范围为冻结候选代码、A授权材料转换、18键绑定和已完成离线测试原件。新增入口`append_not_submitted_once.py`在本角色范围内单列**ACCEPT**。没有据现有证据发现新的阻断性代码、材料或测试缺陷。

T1J于2026-10-16T10:40Z裁定：T452的`PARTIAL`唯一理由“生产追加还需T1J专项审/终审”属于下游其他角色闸，不属于`independent_review`范围。本终稿据此完成角色范围裁定；原T452 `review.json`仍为`PARTIAL`并保持原字节，不回写。T443原`REJECT`也保持不变，其review SHA=`20a6bd577aa088c9823f17127bc434df981b41f58103a49e8c2d205015ca7033`。

**此ACCEPT不是生产追加资格或生产放行。** T452 `PRODUCTION-GATE-STATUS.json`记录T1J专项入口审待办、level1/第二角色证据UNKNOWN、dual-role待处理、production append未执行、追加后readonly/stat和最终生产审未完成、one smoke未授权。以上仍是独立的下游conditions，不反向改写本角色结论，也不表示用户或level1已批准生产动作。

## 冻结对象、A材料与18键

候选：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-t273-nonsubmitted-checksum-20261016T094022Z`。冻结`SOURCE-MANIFEST-T045-FINAL.json` SHA=`af881af30606fd96d751eb4e76fb84b09b8bca8375419eeece650d90a9db0315`（93项；closure=`f76be5dfabdf35f9ff2037823283fed7795c2b90fc1f5e2059e536cae7ac4255`）。native SHA=`25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302`；追加入口SHA=`aee69098bd31c157decb53213582e3384c2669da71414eaa133f35702c2f03ef`。

A材料只将deployment `contract_address`按用户所选A改为checksum地址`0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`；数值地址相同，T452记录7个字节大小写位置不同。材料其他字段/字节、授权及保留闸由T452的`SOURCE-DIFF.json`、`MANIFEST-CHECK.json`、`EXPECTED-BINDINGS.json`及最终澄清原件支撑。本终稿从候选`early_smoke.main`实际算法结果保留18个同名顶层绑定字段，并逐项与T452 `EXPECTED-BINDINGS.json`核对；candidate manifest、gas、asset、deployment及cross-sender哈希均在新`review.json`内列明。T361历史manifest provenance仍为`UNKNOWN`，按T1J裁决不阻当前增量审查。

## Native终态及入口结论

Native终态结论为**ACCEPT**：只处理RID `rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb`、nonce 319、reserve `9360000000000 wei`；seq0..4历史事件字节和hash chain保留，追加seq5；释放仅本笔reserve，实际fee为0，`next_nonce=319`，envelope仍为`70145101650000 wei`；不使用`settle()`、不清其他UNKNOWN。旧`generic settle(0)`/`held=True`按T1J 10:20裁决属已知旧基线限制，不在本轮扩大修复范围。

新增生产main代码审查为**ACCEPT**：SOURCE冻结清单包含确切脚本；main绑定固定生产WalletLock和路径，代码顺序是在锁内核原账本/rid/submit-audit，做当轮chain/latest/pending/balance读取，复核账本，再单次追加并`_load()`核终态。证据由账本旁固定绝对路径引用并验SHA，创建使用独占语义。离线测试覆盖一次追加、chain/nonce/balance/submit-audit漂移、重复入口、缺失/移动/篡改artifact及目录冲突拒绝；没有执行生产入口。

代码保证与runbook条件分开：代码在锁内重读四项，但没有强制记录/校验`lock_acquired_utc`和`snapshot_utc`的先后；runbook须保证` snapshot_utc > lock_acquired_utc`，不得复用09:09:39旧夹具。脚本把`onchain_trace_present=false`写入proof，未按交易hash查询receipt；T1J须在生产前审阅并记录no-trace证据来源。`_load()`依赖永久artifact绝对路径并按SHA重读，但不自身强制权限；runbook须保证账本旁专用目录0500、文件0400、不移动、不覆盖。旧native读者会把新事件视为`LEDGER_EVENT_UNKNOWN`；minimal sender/POSTHOC/跨sender须pin `25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302`或经审后更新。没有证据声称生产已经迁移。

## 测试证据（引用T452原件，本轮未重跑）

T452在完整隔离副本实际完成T273定向6项、T436入口4项、全套122项，全部exit 0；全套耗时5.890秒。副本保留历史bootstrap/evidence并以mkdtemp保留，使用FakeRpc/FakeLock及合成key，外连guard开启；没有真实key、签名或raw交易输出。本轮逐项重算T452修订SHA清单34个条目，均匹配。原始stdout/stderr/exit路径与哈希见`EVIDENCE-SHA256.txt`和新`review.json`的`test_originals`，不复制或改写原测试文件。

T452原始总审查：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t452-20261016T102623Z/review.json`，SHA=`e1a95631690feb08b616695eec14b4b68c791b45107338cf13f47cce5725d3fa`，状态仍为`PARTIAL`。修订证据清单：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t452-20261016T102623Z/EVIDENCE-SHA256-REVISED.txt`，SHA=`3744ed38ba51a00d3f2115860e16a1fd71d0f4873bab5a7b1075e3b2a8c40e2a`；清单内34项实际文件SHA全部匹配。T452 `REVIEW-ADDENDUM.json`和`FINAL-CLARIFICATIONS.json`保留了no-trace字段与授权scope字段更正。本终稿为新增原件。

## 下游conditions与动作边界

- T1J专项入口审、level1/第二角色与dual-role事项按各自流程完成；本报告不替代它们。
- 生产时先真实持锁，再新做同轮对账，记录锁/快照时间与各字段来源路径/SHA；任何不符不得追加或重试。
- 追加后先readonly/stat和最终生产审；之后另行授权才可能执行一次SMOKE。
- 本独审没有联网/RPC、读取真实key、生产锁或账本、签名、广播、启动/停止生产服务，也未修改候选、材料、AGENTS或先前审查原件。T458只在此新目录以独占新建方式写入终稿。

## 原件

- `review.json`：18键、各scope verdict、角色/dispatch区分、条件及测试原件引用。
- `REPORT.md`：本报告。
- `EVIDENCE-SHA256.txt`：本目录产物及所有引用T452原件的SHA256清单；索引自身SHA不自列。
