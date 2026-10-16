[PARTIAL] T452 续审：代码增量通过，生产追加资格仍阻断

时间：2026-10-16 10:35:52 UTC。审查人：非作者独审；model gpt-6-luna / effort xhigh；session UUID `01a14428-863f-78d0-ae17-d25a66eea116`；dispatch OS PID `UNKNOWN_NOT_PROVIDED`（未以脚本 PID 代替）。作者 UUID `01a13b70-334d-7e31-b459-41195823c178`。

## 裁决

- 新增代码增量：`ACCEPT`。A材料转换、冻结91→93项增量、native未提交终态、冻结追加脚本主入口以及6+4+122回归均已离线核验。
- 总状态：`PARTIAL`，因为生产追加和后续smoke仍须T1J专项入口审与终审。本报告不构成生产放行。
- 原T443整体`REJECT`原样保留；其原件没有改写。generic `settle(0)` / `held=True`限制按T1J 10:20裁定为旧基线已知限制，本次不扩大范围修复。

## 冻结清单与A材料

候选`rh-smoke-t273-nonsubmitted-checksum-20261016T094022Z`的`SOURCE-MANIFEST-T045-FINAL.json` SHA256=`af881af30606fd96d751eb4e76fb84b09b8bca8375419eeece650d90a9db0315`，93项逐文件SHA/尺寸均匹配，closure=`f76be5dfabdf35f9ff2037823283fed7795c2b90fc1f5e2059e536cae7ac4255`。

与上一轮冻结91项对照：新增`append_not_submitted_once.py`和`tests/test_t436_append_entrypoint.py`；变更`freeze_manifest.py`及`tests/test_t273_non_submitted_terminal.py`；无删除。两处测试改动把`TemporaryDirectory`替为保留式`mkdtemp`。`SOURCE-DIFF.json`含四个路径的完整unified diff。`freeze_manifest.py`将追加入口纳入FIXED冻结清单；早退SMOKE、create、native ledger rebuild、native_wei、sender和合约相对冻结91项未变。

授权v3 SHA256=`190ef2aeee36d6095b0c6ae5fb946de9bd030b550b22df80d6c2f618eda9232f`，按用户已选A。T412与T436材料的gas-plan、asset-plan、cross-sender-ledger逐字节一致；deployment JSON仅`contract_address`字段改为`0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`。旧新地址数值相同，candidate输入副本有7个大小写字节位置不同。材料转换审查`ACCEPT`；它不等于生产追加许可。

18键按候选`early_smoke.main`第683–684行的实际构造式重算，执行`SmokeBundle.verify()`、`calldata_template_sha()`、`cross_sender_rules_sha()`及`hash_file()`；没有调用`main()`、RPC或签名器。18个真实同名键位于`review.json`顶层，逐键来源和输入SHA在`EXPECTED-BINDINGS.json`。没有复用旧绑定/review/qualification。

## Native终态与追加入口

候选`native_wei.py` SHA=`25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302`。完整检查了`_validate_not_submitted_evidence()`、`_load()`和`append_not_submitted()`：`_load()`验证从seq0开始的完整事件hash chain；`not_submitted`只允许固定RID `rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb`，并要求对应reservation仍pending且unknown、nonce319、reserve `9360000000000`。终态仅释放该reserve，实费0，next_nonce仍319；envelope从79505101650000降至70145101650000。seq0..4原字节不变，新事件seq5。其他UNKNOWN不会被清理，默认`_load()`仍fail-closed。该路径不调用`settle()`。

SOURCE清单现在包含确切脚本`append_not_submitted_once.py`（SHA=`aee69098bd31c157decb53213582e3384c2669da71414eaa133f35702c2f03ef`）。`main()`固定生产lock、账本、T273 LIVE_OUT、EVIDENCE_DIR和失败fixture；调用时先进入锁scope，核账本SHA与目标RID、检查submit-audit，再在锁内读取chain/latest/pending/balance四项，要求4663/319/319/1798090000727195，复核账本SHA后仅调用一次`append_not_submitted()`，随后`_load()`断言nonce319和envelope70145101650000。main绑定`nw.WalletLock(LOCK)`；该类验证canonical lock路径与inode，并使用`flock(LOCK_EX|LOCK_NB)`。

失败材料复制到账本旁永久`EVIDENCE_DIR/original-failure-report.md`，SHA=`b31e3a361b0421f377b49e5561c8684f36301d0c592aeeb4d6e3b9c39d6ed59f`。proof两个artifact均记永久目录内resolve后的绝对路径与SHA；文件0400，最终目录0500。目录独占创建，文件`O_EXCL`，避免覆盖；`_load()`重读并校验路径内容SHA。代码细节见`append_not_submitted_once.py:61-145`、`native_wei.py:31-53,163-231,278-310`。

Freshness/runbook边界：脚本不读09:09:39旧夹具，而是在持锁代码块内生成新的四项RPC读取；但只写RPC之后的`captured_utc`，未写`lock_acquired_utc`/`snapshot_utc`配对，`_load()`也不验证新鲜度。生产runbook必须记录这两个时间并强制` snapshot_utc > lock_acquired_utc`，同时保留`chain_id=4663`、`nonce_latest=nonce_pending=319`、`balance_before_wei=balance_after_wei=1798090000727195`、`submit_audit_exists=false`、`onchain_trace_present=false`及各自来源路径/SHA。脚本未按交易hash查询receipt；它将`onchain_trace_present=false`写入proof，依据是nonce未消费和无submit-audit。T1J追加审必须核验并记录该no-trace依据。`_load()`会沿永久绝对路径重读artifact，但本身不检查文件权限；runbook须保持证据目录固定不移动、不覆盖，目录0500、文件0400。

测试中的`FakeLock`/`FakeRpc`仅用于本地fixture。本审未获取真实锁。`reconcile_and_append_once`保留可注入`lock_factory`的测试helper；生产操作只走冻结脚本main命令，不得直接调用helper。T1J已把旧`held=True`限制定为不阻本scope的基线问题；此认定不表示生产追加获批。旧读者遇到新`not_submitted`会报`LEDGER_EVENT_UNKNOWN`；minimal sender、POSTHOC、跨sender读者须pin本次native SHA，或经后审更新SHA。没有证据称生产已迁移。

## 回归及离线反例

测试在OUT内以`mkdtemp`建立410文件的全新候选副本；保留`test-fixtures`、bootstrap、历史evidence，排除.git/cache及manifest明确排除的runtime test-artifacts。临时目录保留。测试网络由候选`network-guard/sitecustomize.py`阻断，Git协议设为`none`且仅allowlist本地git fixture子进程；追加入口只用FakeRpc。结果：T273定向6/6、T436入口4/4、全套122/122，均exit0，全套耗时5.890秒。stdout/stderr/exit原件在`t452-122-iu2pahqo/`。

T273覆盖真实保存账本副本的seq0..4保留、单终态、重复native追加拒绝、篡改facts/evidence SHA、其他UNKNOWN保留、普通append不能创建not_submitted、A地址材料和合成key地址校验；合成key仅内存，测试验证小写to拒绝和checksum地址通过，未输出签名或raw交易。T436覆盖正向一次追加、四种chain/nonce/balance差异拒绝、submit-audit/账本漂移/live目录缺失在RPC前拒绝、重复入口在RPC前拒绝。

额外离线反例均在保留fixture副本：missing/moved reference拒绝为`NOT_SUBMITTED_EVIDENCE_SOURCE_MISSING`；改字节副本拒绝为`...SOURCE_MISMATCH`；已存在EVIDENCE_DIR拒绝且RPC数0、账本和哨兵未变；O_EXCL文件冲突拒绝且RPC数0、账本和哨兵未变。具体值见`negative-examples.json`及`manual-negative.stdout/stderr/exit`。生产账本/锁未读写，外连/RPC均为0。

## 生产准入、历史基线与原T443

生产追加资格单列`BLOCKED`。候选中已有且冻结了确切追加脚本，但本审没有执行production main、生产RPC、生产lock或生产ledger，也没有签名/广播。生产追加还须T1J专项审该入口；之后按同轮freshness字段持锁对账、追加后readonly/stat及最终终审，才可能另批1次SMOKE。v3的A选择仅限定当前审查/材料转换，不取代上述门槛。bootstrap于`2026-10-17T00:00Z`到期。

T361声明baseline manifest SHA=`6462c8078f7eb1c8b2af2d297ffbbf85d31cebe18458bbbc431ab4730fa40788`；本地T361清单SHA=`4c2b5755f91c65a12a50b6e1992ee7fa7d530e7833d05534a22923f85f6d5dde`。只读`git log`未找到该manifest匹配提交行，provenance为`UNKNOWN`；按T1J裁定不阻增量审查，不编造commit/path。原T443 `review.json` SHA=`20a6bd577aa088c9823f17127bc434df981b41f58103a49e8c2d205015ca7033`，其`REJECT`保持不变。

## 证据索引

- `review.json`：总状态及各scope判定；含18个同名绑定字段和`role=independent_review`。
- `REVIEW-ADDENDUM.json`：修正review.json中no-trace字段的一句录入歧义；不改变判定。
- `MANIFEST-CHECK.json`、`MANIFEST-CLOSURE-CHECK.json`：93项SHA/size与closure。
- `SOURCE-DIFF.json`：相对冻结91项完整增量diff。
- `AUTHORIZATION-SCOPE-CHECK.json`、`EXPECTED-BINDINGS.json`、`negative-examples.json`、`BASELINE-PROVENANCE.json`。
- `t452-122-iu2pahqo/`：独立完整副本、运行器、6/4/122测试原始stdout/stderr/exit及保留夹具。
