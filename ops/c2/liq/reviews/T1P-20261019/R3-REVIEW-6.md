# R3-REVIEW-6：上实盘前最后一批工具 独立评审（独审 #6，非作者）

日期：2026-10-19（UTC 2026-10-18T23:5xZ）。全程只读：没有连网，没有 ssh，没有改动被审文件，没有删除任何东西。复跑和实验都在 scratchpad 的新目录 `rv6/` 里做。

> 写法说明：本报告**有意不出现**那三个大写标记字串（合成 / 未知待用户 / 占位 三个词的大写形式）。这样本报告可以直接拿来当先决条件原件，而不会被 `g32_final_record.py` 正式模式的标记扫描误拒（见 R6-N-4）。文中提到它们时都用小写。

**被审文件**（开工前 sha 全部与派单一致，完整列表见 §5）：
- `pkg-template/materials/monitor_live_r3.py` `20a0570b…`
- `tools/g32_submit_probe.py` `ab41c2d3…`
- `tools/g32_final_record.py` `b1deae93…`
- `tools/g32_regen_evidence.py` `cd9f5852…`
- `tools/g32_configs.py` `4348865d…`
- `freeze.sh` `572086d6…`
- `deploy-params.json` `ea96bc10…`
- README-CUTOVER-R3 S2.0b / S2.1–S2.4

**对照基线**：
- freeze、g32_configs、deploy-params、monitor 用的是 #4 时留在 scratchpad 的原文（`8962fd18`、`5729164b`、`fa3792fd`、`297ce228`），逐行 diff。
- b2 的口径以 `W3/python/b2/arb_runtime_adapter.py` 为准：`verify_final_level1_binding` 在 L475-538，`_validate_evidence_doc` 和 `load_evidence_bundle` 在 L350-473，`read_regular` 的上限是 16 MiB。

---

## 0. 裁定：**ACCEPT_WITH_FINDINGS**

| 级别 | 数量 | 编号 |
|---|---|---|
| BLOCKER | 0 | — |
| SHOULD-FIX | 1 | **R6-SF-1**：合成的 readonly 评审证据可以一路通过各道闸，被绑进正式终审记录 |
| 需关注 | 4 | R6-A-1 … R6-A-4 |
| NIT | 5 | R6-N-1 … R6-N-5 |

- 五个必答问题里，(2)、(3)、(4)、(5) 都成立。
- (1) 在 b2 字段形状、`commit_sha256` 口径、host_files 范围三方面成立，但"能否被合成输入绕过"这一点有缺口，即 R6-SF-1：工具链没有任何一处检查被绑定的证据内容是不是合成的。
- 修法很小：在 `g32_final_record.py --mode formal` 和 `g32_configs.py check --variant live`（不带 `--sandbox-root` 时）读出 readonly_review 证据，做标记扫描。建议在**出正式终审记录之前**修好，或由一级明确豁免。

---

## 1. 五个必答问题

### (1) 终审记录工具 `g32_final_record.py`

**字段形状：严格满足 b2，PASS。** 逐条对照 b2 `verify_final_level1_binding`：

| b2 检查 | 工具的做法 |
|---|---|
| `schema` / `decision` / `reviewed_candidate_sha256`；author 和 reviewer 非空且不相同 | 写 `RECORD_SCHEMA` 和 `"ACCEPT"`；摘要取自包的 FREEZE-RECORD，且要求所有包一致（`PACKAGES_DIFFER`）；`check_people` 拒绝 author 与 reviewer 为空或相同 |
| ART 记录：sha、`decision=ACCEPT`、摘要、author/reviewer 与终审记录一致 | ART 记录由 `cmd_art` 生成，字段一致；`record` 阶段核对 `binding_plan_sha256` 和摘要 |
| commit 记录：schema `t566-commit-binding/v1`、`commit_sha256 == reviewed_commit_sha256`、`source_manifest_sha256 == reviewed_source_manifest_sha256 == sha256(manifest 原文)` | `commit_doc` 与 `record` 的取值都出自同一个变量；source manifest 是包内 `FROZEN-SOURCE-MANIFEST` 的逐字节副本 |
| host_files 非空、不重复、hex64；`read_regular` 加 sha（≤16 MiB） | 列表由包内文件、staging 文件、授权原文、两份命令文件组成；有重复就以 `BOUND_PATH_LISTED_TWICE` 拒绝；最大的文件是 7.9 MB 的二进制，在上限内 |
| prerequisites：`prerequisites_status=PASS`，每项 `status=PASS`、`path`、hex64 sha | 每项都写 PASS（由一级断言）；正式模式要求三个必需标签齐全 |
| `art_repository_path` 是绝对路径、`art_commit` 是 40 hex、相对路径里没有 `..`；`git show commit:relpath` 输出等于 ART 原文 | `check_people` 核这三项；`record` 阶段在本地先跑一遍 `git show`，字节不同就拒绝 |

- 沙盒 FR3 用工具生成的记录跑 `g32_live_preflight --mode full`，结果 PASS（也就是真实 b2 的 `verify_final_level1_binding OK`）。
- 负例 FRN1–4 的结果都符合预期：摘要不符、授权原文被改、host 文件缺失、正式模式遇到合成 ID，全部被拒。

**`commit_sha256` 的口径：站得住，附说明。**
- b2 只要求 commit 记录和终审记录两边的值相等，不会自己去重算。工具把它定义为 `sha256(git cat-file commit <art_commit> 的原始字节)`，这个定义写进了 commit 记录的 `definition` 字段。
- 这个值可以复现：同一个 commit 对象在任何机器上输出的字节都一样。它把 ART commit 的 tree、parent、作者和提交说明都绑进了一个 SHA-256。
- 再看 ART 记录本身：它内含完整的绑定计划（包括 source manifest 的 sha 和全部 host_files），又由 `art_record_sha256` 和 `git show` 两道检查钉死。所以整条链从 commit 到源码清单都是 SHA-256 绑定。
- 需要说明的一点：字段名 `reviewed_commit_sha256` 原意更像"被审代码所在的 commit"。这里实际是"装着 ART 记录的那个 commit"。代码身份由 `reviewed_source_manifest_sha256` 承载，它覆盖 worktree 全部 307 个文件，比一个 commit 更强。W3 本身不是 git 仓库，所以这个选择合理。

**host_files 的覆盖范围：没有漏绑，也没有误绑会变的文件，PASS。** 我把上线后会被读取的文件逐一核了一遍：
- 每次授权刷新都会重读的：
  - runtime-config、证据清单（证据文件本身由清单逐个钉 sha）、four-inputs（它引用的文件由 `record_inputs.reference` 按 path+sha 校验）、attempt-history、原生账本，这几项都直接绑定；
  - Python 文件由 `r2_candidate_digest` 在每次刷新时重新哈希，必须等于终审记录里的摘要；
  - 终审记录本身由签发器的 pins 管。
- Rust 启动时读的：二进制、sender 配置（它钉住了 code-registry、python_files 和 `signer_sha256`）、conf（它钉住了 universe、evidence、layouts、tax 的 sha），这些都直接绑定；`v2_fee_table.toml` 等其余包内文件经由已绑定的 SHA256SUMS 覆盖，启动脚本每次启动都会跑 `sha256sum -c`。
- 会变化的文件都没有被绑：
  - 生产账本、钱包锁、`readonly_state` 下的各项进入了 `forbidden`；
  - `<pkg>/sender|runs|logs/` 进入了 `mutable_dirs`；
  - `run.pid`、`run.workdir`、`run.lock`、`.cutover.lock`、`PERMANENT_STOP.flag` 以及巡检和日志器脚本，本来就不在 `PKG_FIXED` 里。
- 新旧证据目录都按设计处理：旧 `evidence/` 下 8 份沿用的文档通过新清单间接绑定，它们在 new-dir 布局下不会被改。

**能否被合成、占位或早于授权的输入绕过：部分可以。**
- **合成证据可以绕过，这就是 R6-SF-1。** 正式模式只对 ID 和先决条件原件做标记扫描，**从不打开被绑定的证据清单和证据文档**，只取它们的 sha。用 `g32_regen_evidence.py --mode synthetic` 出的证据，reviewer 是 `sandbox-synthetic-…`，同时 `test_only_fixture=false`、`origin=primary`。b2 的生产加载器（`allow_fixture=False`）会照单全收：沙盒 `regen-evidence-r3.out` 的 self_check 为 PASS，reviewer 正是这个合成 ID。之后 freeze（只核 hex64 且不等于旧钉值）、盒上 DRY check（只比 sha，EVR1b PASS）、preflight full（EVR1c PASS）、正式终审记录，全都不看证据内容。
- **占位证据**（旧 readonly_review 的 reviewer 是小写形式的 unknown_needs_user）：已经被挡住。live freeze 要求覆盖钉值是 hex64（EVR3），gen 要求它不等于旧钉值（EVR4），所以旧清单进不了 g32L。
- **"早于授权"的时间检查很弱，见 R6-A-2。** 它比较的是 Mac 上那份授权原文副本的 mtime，拷贝一次就能满足。真正起作用的是授权原文的 sha 绑定。
- **标记扫描大小写敏感，见 R6-N-1。** 小写的 `sandbox-synthetic-x` 作为正式 ID 能通过。

### (2) 证据重出 `g32_regen_evidence.py`：只换 readonly_review，其余 8 份逐字节沿用；new-dir 下两个包互不影响 —— PASS
- 代码层面：
  - 先逐份核对旧清单 9 份证据的 sha（`EXISTING_EVIDENCE_CHANGED`）；
  - 然后 `refs = dict(old_manifest["evidence"])`，只替换 `readonly_review` 一项；
  - 新清单按 `rt.REQUIRED_EVIDENCE` 的顺序重排，这 9 个键正好是旧清单的全部键，所以没有丢项；
  - `config_sha256` 和 `candidate_sha256` 原样沿用。
- 实测：拿沙盒新清单和 T1N staging 的旧清单逐项比，相同 8 项，不同的只有 `readonly_review`，没有多出来的键，config 和 candidate 都相等。新的 readonly_review 指向 `evidence-r3/`，其余 8 份仍指向盒上原来的 `evidence/` 路径，sha 不变。
- 我扫了旧证据目录：大写标记只出现在 `readonly_review*.json` 里，其余 8 份是干净的，可以照旧沿用。
- 两个包互不影响：
  - g32s 的 python 配置和包内 deploy-params 都没有覆盖项，继续用旧清单 `2fce78d9`（EVR2a–c）；
  - g32L 用 `effective_staging` 拿到 `evidence-r3` 的路径和覆盖钉值（GC3 `effective_staging`、gen、cross_check、check）；
  - new-dir 布局只**新增**文件，旧 `evidence/` 一个字节都不动。沙盒盒树里，最后 `evidence/evidence-manifest.json` 仍是 `2fce78d9`。
- 正式模式的保护：reviewer 的标记检查不区分大小写（`.upper()`）；blockers 必须为 0；verdict 只能是 ACCEPT 或 ACCEPT_WITH_FINDINGS；reviewer 不能等于 author。
- 小瑕疵：`author` 不传时默认取旧文档里的 author_id，正式模式不对它做标记检查。不过旧文档里的 author 是真实 UUID，所以没有实际影响，算 NIT。

### (3) live-r3 的累计上限 = max(事件, rollup, 账本 submit_started)：会不会误停或漏停 —— 不会误停；漏停只出现在两路数据同时失效时，PASS
- **不会误停。**
  - 生产扩展账本的 genesis 要求 `submit_started_counts` 为 0（GC3 轻重放和 b2 都核），所以账本里的 `submit_started` 行数就是本授权批次真实开始提交的笔数。
  - Rust 在 `submit_started >= 20` 时拒绝再发（S:1420/1459），b2 也一样（只统计 arb，probe 上限为 0）。所以正常情况下三路数据都不会超过 20，而规则是严格的"超过 20 才 TERM"（`broadcast_cap_reasons` 用的是 `total > cap`）。
  - 只有 Rust 自己的上限失守时，这条规则才会触发。这正是它该干的事。
  - rollup 这一路恒为 0（§9.4：这个构建从不累加），只会让最大值偏小，不会导致误停。
  - 账本里已经有 stop/unknown/aborted 行时就 TERM，这是正确的：账本停了，本来就不该再发。
- **漏停只在两路同时失效时出现。**
  - 账本读不到或有坏行时返回 None，这时退回事件和 rollup 计数，并打 `UNKNOWN:` 告警（M4j）；
  - 事件行被丢时，账本计数顶上（M4h：事件只剩 3 行、账本有 21 行，照样 TERM）；
  - 只有两路同时失效才会漏，而且只告警、不 TERM。主闸仍是 Rust 的批次上限。
  - 检测是事后的：最长延迟一个采样间隔（20 s）。
- 新旧 diff 只涉及 `ledger_scan`、`live_cap_reasons`、main 里的调用顺序和样本字段；`ledger_stop_reasons` 的行为保持不变。单测 20/20；4 个变异（#4 时做的）在新版上仍然成立。

### (4) submit 探针：只发 1 个只读请求，不可能在 GO 中触发 —— PASS
- **只发 1 个请求。**
  - `g32_submit_probe.py` 只调用一次 `opener.open`，超时 10 s。
  - `NoRedirect.redirect_request` 返回 None：遇到 3xx 不会跟随，urllib 直接抛 HTTPError，按失败处理。
  - `ProxyHandler({})` 关掉了环境变量里的代理。
  - 没有重试循环。
  - 请求体固定是 `eth_chainId`（只读）；校验 chain_id，并要求 URL 是 https。
- **不可能在 GO 中触发。**
  - 调用处在 cutover 第 278-290 行，位于 `#@IF live` 块（266-294）里面，外层要求 `PRECHECK_SUBMIT_URL=1`，内层还要求 `MODE = DRY`；GO 里即使设了这个变量，也只打 WARN。
  - ROLLBACK 不会调用 `python_checks`。
  - 渲染后的 readonly cutover 里相关字串出现 0 次；readonly 包的 `tools/` 下只有 `g32_configs.py`（U6c）。
  - freeze 只往 live 包里装这个工具（FZ:265）。
  - 沙盒和单测都只用 `--dry-print`，全程没有发出任何请求（U6a–e，5/5）。

### (5) freeze 的各项强制：live 四条 + dep-file 必选 + 证据钉值不能是占位 —— 全部生效，PASS
- **live 四条强制**：
  - 旧包必须是 g32s（N5b，rc 64）；
  - 必须给 `--expect-r2-digest`（hex64），且与实际摘要相等（N8，rc 20）；
  - 必须给 `--live-monitor`（N9a，rc 64）；
  - 二进制必须带 CSC，否则拒（N9b，rc 20；FZ:208）。
- **dep-file 必选**：
  - readonly 和 live 都要求（FZ:93），缺了就 rc 64（SF1q）；
  - `--allow-no-dep-file` 与 `--dep-file` 互斥（SF1r），用了会记入 FREEZE-RECORD（SF1s）；
  - 正式终审记录会拒绝没过 dep 闸、或用了豁免的包（`FORMAL_PACKAGE_FROZEN_WITHOUT_DEP_FILE_GATE`）；
  - 用 R3-9 的 `.d` 实测：66 个输入里 65 个在清单内，1 个 ABSENT（SF1d/m，以及 #5b 我自己的实跑）。
- **证据钉值不能是占位**：
  - live 遇到 `TODO_TIER1_…` 时 rc 64（EVR3，FZ:112-113）；
  - gen 要求覆盖钉值不等于旧钉值（EVR4/4b）；
  - 路径覆盖指错时，freeze 能过，但盒上 DRY 会 FAIL（EVR5b），属于安全方向。

---

## 2. 发现表

| ID | 级别 | 文件:行 | 问题 | 可复现的失败场景 | 建议 |
|---|---|---|---|---|---|
| **R6-SF-1** | SHOULD-FIX | `g32_final_record.py` `build_plan`（staging 那段循环只算 sha）；`g32_configs.py` `live_checks` 的合成检查只针对终审记录（:578-582），不看证据；b2 `_validate_evidence_doc`（readonly_review 只核 reviewer≠author 和摘要）；`g32_regen_evidence.py` 合成模式产出的文档带 `test_only_fixture=false`、`origin=primary` | 合成的 readonly 评审证据在 b2 眼里与生产证据无从区分，下游四道闸（freeze、DRY check、preflight、正式终审记录）都只比 sha，不看内容 | 一级误把沙盒的 `ev-r3/evidence-r3/` 上传到盒上（或者用 `--mode synthetic` 出了一份），再把它的 sha（例如 `e1734cd4…`）填进 deploy-params → live freeze 通过 → DRY check 通过（同 EVR1b）→ preflight full 通过（同 EVR1c）→ 正式终审记录通过 → **live 在没有真实非作者 readonly 评审的情况下获得授权** | 正式终审记录（以及不带 `--sandbox-root` 的 live check）读取被绑定清单里的 `readonly_review` 和它的 source 文档，不区分大小写地扫描三种标记加 `sandbox`；同时要求 `verdict ∈ {ACCEPT, ACCEPT_WITH_FINDINGS}`、`blockers == 0`。更稳妥的做法是对 9 份证据全部做这项扫描 |
| R6-A-1 | 需关注 | `cutover.sh:110-115`；`g32_configs.py` `auth_check`（:600-613） | GO 时只核"授权文件和 `LIVE_AUTH_SHA256` 自洽"，不核它是不是终审记录绑定的那份授权（记录里有 `user_authorization.{path,sha256}`，以及含该 sha 的 live 命令文件） | 用户改写了一份新的授权原文 F2，GO 时用的是 F2，而记录绑定的是旧的 F；F 仍在盒上，签发器的校验照样通过 → 实际运行所依据的授权和终审记录不一致。资金上限由 b2 常量决定，不受影响；受影响的是审计链 | live check 带 `--require-live-auth` 时，增加 `LIVE_AUTH_SHA256 == record.user_authorization.sha256` 和路径相等两项比较 |
| R6-A-2 | 需关注 | `g32_final_record.py` `check_time` | "生成时间晚于授权"比较的是 Mac 上授权原文副本的 mtime（精确到秒）。`cp` 不加 `-p` 时，mtime 就是拷贝时刻，检查必然成立 | 防不住"在用户确认之前就出记录"。不过真正起作用的约束是记录绑定了授权原文的 sha：原文不存在就出不了记录 | 在 README 里写明这只是 sanity check；或者让用户在授权原文里写入 UTC 时间，由工具解析后比较 |
| R6-A-3 | 需关注 | `g32_final_record.py` prereq 循环 | 先决条件的 `status=PASS` 由一级断言，工具只扫标记，不核内容。例如一份结论为 REJECT 的评审原件也能被绑定成 PASS | 人为失误 | 至少对两个 `*_review_accept` 标签做"含 ACCEPT、不含 REJECT"的粗检，或者在 README 里明确这是人工责任 |
| R6-A-4 | 需关注 | 终审记录的 `immutability` 说明；README S2.0b 第 7 步 | 记录出具后，原生账本、旧 `evidence/` 下 8 份文档、runtime-config、授权原文、ART 仓库里的那个 commit，都必须一直不变；签发器每次授权刷新都会重新哈希，任何一项变化都会让它停发（sticky） | 有人在盒上往原生账本追加记录（例如误跑了 b2 的 r7 流程）→ live 签发器停止发租约（失败即关，但要人工处理） | 把这份清单写进巡检，定期核对 sha |
| R6-N-1 | NIT | `g32_final_record.py` `MARKERS` 和 `check_people`、prereq 扫描；`g32_regen_evidence.py` review_raw 扫描 | 标记扫描大小写敏感：`sandbox-synthetic-a` 能作为正式 ID 通过；regen 对 reviewer_id 做了 `.upper()`，但对原件没做，两边口径不一致 | — | 统一改成不区分大小写，并加上 `sandbox` |
| R6-N-2 | NIT | `g32_final_record.py` `build_plan` | 正式模式不强制 `--expect-r2-digest`，也不核 live 包的 `live_monitor == live-r3` 和 `check_sender_config == 1` | 用 `--live-monitor none` 冻出的 g32L 也能被正式绑定 | 正式模式下把这三项设为必选 |
| R6-N-3 | NIT | README S2.1 的示例命令 | 示例已过时：`--source-manifest FIX3-SOURCE-MANIFEST.sha256` 是旧口径（freeze 会报"W3 sources != manifest"）；`--dep-file …/target-aarch64/…` 是 FIX3 那次构建的 `.d`，配上 R3-9 二进制会报 `DEP_TARGET_IS_ANOTHER_BINARY`；二进制的说明还写着 "FIX3" | 照抄会被拒，安全方向，但白费一轮 | 改为 `FIX3-SOURCE-MANIFEST-r3b.sha256`（或新生成的清单）、`target-aarch64-r3-9/…/g2-live-shadow.d`、`frozen-r3-9/g2-live-shadow`（`d63597ec…`） |
| R6-N-4 | NIT | `g32_final_record.py` prereq 扫描；`g32_regen_evidence.py` review_raw 扫描 | 对原件做纯字串扫描：一份真实评审只要引用了沙盒的合成标记字串（很多报告会写），就会被正式模式误拒 | 安全方向，但很烦人（本报告已刻意避开） | 只扫结构化字段，不扫自由文本；或者只在 ID、source_id 这类字段上扫 |
| R6-N-5 | NIT | `sandbox/run-sandbox.sh` 里那几处 `cp -Rp "$S3"` | 负例副本会把 `staging-r3/out/`（一级真实冻结出来的包，每个约 22 MB）整个复制进去，一次沙盒的 `neg/` 达到 871 MB | 磁盘占用 | 复制时排除 `out/`、`logs/`、`frozen*` |

---

## 3. 实际运行的命令与结果

| # | 命令 | 结果 |
|---|---|---|
| 1 | 对派单列出的被审文件做 `shasum -a 256` | 全部与派单一致（§5） |
| 2 | 用 #4 留存的原文逐行 diff freeze / g32_configs / deploy-params / monitor | 改动与 §9–§11 的说明一致，结论见 §1 |
| 3 | `rsync staging-r3（不含 out/logs/frozen*）+ python → rv6/w3`，在 `cd /` 下执行 `python3 -B tests/<t>.py` | test_final_record **15/15**、test_regen_evidence **6/6**、test_monitor_live_r3 **20/20**、test_submit_probe **5/5**；没有产生 `__pycache__` |
| 4 | `bash W3/staging-r3/sandbox/run-sandbox.sh rv6/sbx`（`a9d7049c…`） | **TOTAL expected=176 unexpected=0**，rc=0。运行前后 staging-r3（不含 out/、logs/）的 sha 不变；`find W3 -newer marker`（不含 reports）结果为空 |
| 5 | 拿沙盒的新证据清单和 T1N 旧清单逐项比较 | 相同 8 项，不同的只有 readonly_review；config 和 candidate 一致 |
| 6 | 读沙盒合成证据的 readonly_review | reviewer 是 `sandbox-synthetic-readonly-reviewer`，`test_only_fixture=false`，`origin=primary`；regen 的 self_check 用 b2 `allow_fixture=False` 跑出 PASS（这是 R6-SF-1 的证据） |
| 7 | 用 grep 扫旧证据目录的标记 | 只有 `readonly_review.json` 和 `readonly_review-source.json` 带占位标记 |
| 8 | 渲染后的 readonly cutover 中查探针，readonly 包中查 `tools/` | 探针字串 0 次；`tools/` 下只有 `g32_configs.py` |

## 4. 未覆盖范围
- 没有在 Linux 上执行 cutover。探针在真实网络下的行为没有验证（按约束不连网）。
- 正式终审记录和正式证据重出的正例没有跑：需要真实的授权原文、评审原件和 ART 仓库。沙盒只跑了合成模式，外加正式模式的拒绝路径。
- 没有审 b2 的完整语义，只核了与本批工具直接对接的函数。
- 没有审盒上环境：git 是否已安装、ART 仓库放在哪里。

## 5. 被审文件 sha256（审查时）
```
20a0570bb83c71cd01602f9debb266436e82a1e273da9a2deca5c964bc6a332a  staging-r3/pkg-template/materials/monitor_live_r3.py
ab41c2d3dbbd9a0a6a64e44e0e0f17e20ff6061353973f9e29f8fa5e0ac76796  staging-r3/tools/g32_submit_probe.py
b1deae9393327e49ac56222aeb65c012c7eebd06d46674643962a03f2df1ddae  staging-r3/tools/g32_final_record.py
cd9f58521a2c935789f62a2a3a7afc1e4b9ceb7b0154046fd647b79a5649de4d  staging-r3/tools/g32_regen_evidence.py
4348865d7183966b6d23e236a08486d1245c08bccb27dcf8db6ba3ea5c095ffa  staging-r3/tools/g32_configs.py
572086d6cc80a7acf4fd2c0afb81d877a773a732d5f9433688376272060ab615  staging-r3/freeze.sh
ea96bc10dd7b542cc0f325b9381a094c3f75756044df3a7d24e18ae24cef6af7  staging-r3/deploy-params.json
d2d5ec1af71d29842043fcc06c215e07d02ecbd4d39f218c84c6f1561c1ddcd7  staging-r3/README-CUTOVER-R3.md
82bafea68a19d3f82d1f1089b8644113fa906e63e5df2ddb7a5afee3bd606e8a  staging-r3/cutover.sh
623c69cd3e399dc065d3d60af417dd71192179d36638fc33d04713072a4f9cf3  staging-r3/tools/g32_depfile.py
d71f732ba15f8ad62c2b1c86ea019c64e6a35e4a026fc313804a099e6a75f1b6  staging-r3/tools/g32_live_preflight.py
a9d7049cb0173557f782774ecac5e66c0a9e07de68ce3b9406967599db2a1477  staging-r3/sandbox/run-sandbox.sh
f994878f07dfecf657d67547ab791a4ee7d7f5cc5cf07c3ddbfec2148406908f  staging-r3/tests/test_final_record.py
8849ab92d5cdcde1bb2a99921d196855477aef017d79e03f43ac7501d7020788  staging-r3/tests/test_monitor_live_r3.py
017e4c2471348afa19efee80ed1ceb4eb784d8813a437fce56c3c37b2c9bfa2b  staging-r3/tests/test_regen_evidence.py
ea1b94dce7407b31cf67c6dbe1369488244282a75285ab5c7dad6a86c0f8bdec  staging-r3/tests/test_submit_probe.py
46859acdc0d0d0253994e66b01adc4d9f4be230ef2cec5b544f557b1240709ef  reports/R3-PACKAGING-SANDBOX.md
```
对照基线（scratchpad 中 #4 时的原文）：freeze `8962fd18…`、g32_configs `5729164b…`、deploy-params `fa3792fd…`、monitor `297ce228…`。

---

## 6. #6b 快速复核（非作者）：R6-SF-1、R6-A-1、NIT①–④ 是否关闭

本节写于 UTC 2026-10-19T00:2xZ。约束与前文相同：只读，不连网，不删除任何文件；本次只在本报告末尾追加这一节。和前文一样，正文里不出现那三个大写标记字串。

**被审文件**（sha 与派单一致）：
- `cutover.sh` `e5b21d8f…`
- `tools/g32_configs.py` `00ddaa90…`
- `tools/g32_final_record.py` `77e25231…`
- `tools/g32_regen_evidence.py` `fb731046…`
- `README-CUTOVER-R3.md` `53baa9ac…`
- 另有 `tests/test_final_record.py` `d4bb81c5…`、`tests/test_regen_evidence.py` `7ff64011…`、`sandbox/run-sandbox.sh` `80fd6dc9…`

**对照基线**：我在 #6 时复制到 scratchpad（`rv6/w3`）的上一版，即 `82bafea6`、`4348865d`、`b1deae93`、`cd9f5852`，逐行 diff。

### 6.0 结论

| 项 | 结论 |
|---|---|
| R6-SF-1（合成或占位的 readonly 评审证据进入 live 授权） | **已关闭**。现在有三道各自独立的闸，用同一套规则 |
| R6-A-1（GO 时用的授权与终审记录绑定的不一致） | **已关闭**。exit 26 位于 sha 自洽检查之后、取锁之前，远早于 GO 1/10 |
| NIT①（标记扫描大小写敏感，且口径不一） | **已关闭** |
| NIT②（正式模式三项必选） | **已关闭** |
| NIT③（README 示例过时） | **已关闭** |
| NIT④（评审正文里引用标记会被误拒） | **已关闭** |
| readonly cutover | **不受影响**：渲染结果与 #6 那轮逐字节相同，差别只有两个配置 sha（它们含包路径） |

到这里，#6 的 SHOULD-FIX 已全部关闭。R3-REVIEW-6 的总裁定维持 ACCEPT_WITH_FINDINGS，剩下的是需关注 A-2、A-3、A-4（已写进 README §4b），以及下面新增的一项 NIT。

### 6.1 R6-SF-1：正式模式还能不能被合成或占位的评审证据绕过？——不能

**三道闸。**
1. `g32_final_record.py`：正式模式在 `build_plan` 里打开被绑定的 `evidence_manifest` 所指的 readonly_review 文档及其 `source_files[0]`，不合规就以 `REVIEW_EVIDENCE_NOT_PRODUCTION (R6-SF-1)` 拒绝。art 和 record 两个阶段都会执行，而且在写任何文件之前（R6n、R6n2：拒绝时输出目录不存在）。
2. `g32_configs.py check --variant live`：读 python 配置所指的同一份证据，不合规则 FAIL。只有同时带 `--allow-synthetic` 和 `--sandbox-root` 才降为 INFO，单给 `--allow-synthetic` 本身就会 FAIL（R6e）。我 grep 过 cutover.sh，里面没有这两个参数，所以盒上的 DRY 和 GO 走的一定是严格口径（R6a/b/c）。
3. `g32_regen_evidence.py`：正式模式在写文件前先用同一规则自检产物；合成模式产出的 `production_review` 恒为 false（R6f）。

**规则内容**：
- 证据文档和 source 文档里所有字符串字段值递归扫描，不分大小写，标记共五个（三个原标记，加 sandbox、todo）；
- 两份文档的 verdict 都必须是 ACCEPT 或 ACCEPT_WITH_FINDINGS；
- blockers 必须是 int 且为 0（`type(...) is int`，所以 True 会被拒）；
- reviewer 非空，且不等于 author；
- source 的 `fields` 里 reviewer、author、reviewed_candidate_sha256 三项与证据文档一致。

**三处是否同一规则**：
- 我用 AST 比了一遍：final_record 和 regen 的 `marker_hits`、`review_evidence_problems` 逐 AST 相同；configs 只在写法上有差别（多了一个中间变量和一处类型注解），语义相同。
- 我另外直接调用三个模块的函数，拿 8 种输入试，三处结论全部一致：干净样本通过；小写 sandbox 的 reviewer、小写的未知待用户 ID、`blockers=True`、`verdict=REJECT`、缺 source、source 字段不一致，全部被拒。

**实际的旧占位和沙盒合成证据都被挡住**：
- 旧占位 readonly_review 的 reviewer 和 source_id 都带标记，而且缺 verdict 和 blockers；
- 沙盒合成证据的 reviewer 和 source_id 带 sandbox 标记；
- 沙盒里对一份够格的 g32L（R3-9 二进制、dep 闸、live-r3、CSC=1，R6l/m）跑正式 `art`，对合成证据被拒（R6n），对正式证据得到 `ART_WRITTEN`，且 `production: true`（R6o/o2）。

**剩余边界**：如果有人故意给出一个看起来干净的假评审人 ID，工具无法识别，这属于人为伪造，不在工具职责内。另外，9 份证据里只扫 readonly_review；其余 8 份是沿用的，我在 #6 已确认它们是干净的。

### 6.2 评审正文引用标记还会不会被误拒？——不会，只有一个窄口径的副作用
- 先决条件：正式模式只扫**标签**（`has_marker(label)`），原件正文只取 sha，不读内容。
- regen：只扫 reviewer、author 和评审原件的**文件名**；文件名会进入 `original_review.path` 和 source_id，所以与证据扫描一致。正文只进 sha，不进任何 JSON。
- 作者的 R6i 用了一份正文故意引用全部 5 个标记的原件，正式重出得到 `production_review: true`。单测 19/7 中也有对应用例。
- 新增 **R6b-N-1（NIT，安全方向）**：子串匹配 `todo` 会误伤普通单词。我实测 reviewer 为 `todorov` 时三处都拒；像 `mastodon` 这样的文件名也会中招。建议 todo 改成按单词边界匹配，或者从 ID 扫描中去掉；否则就在 README 里提醒 ID 和文件名避开这个子串。

### 6.3 exit 26 是否在取锁和 GO 1/10 之前？——是
- 源码里 `record_auth_gate` 和调用都在 `#@IF live` 的 GO 分支内（cutover.sh L110-129）。顺序是：
  1. 原有的 LIVE_AUTH 非空、文件存在且不是符号链接、sha 自洽检查；
  2. 从 `$STB/runtime-config.json` 取 `final_level1_record_path`，读不出就 fail（exit 20）；
  3. `record_auth_gate` 要求路径和 sha **都**等于记录里的 `user_authorization`，不等或记录读不出就 exit 26。
- 之后才是 `if [ "$MODE" != DRY ]` 里的 `exec 7>"$NB/.cutover.lock"` 取锁、建 logs 目录、tee 日志，再往后是 DRY 那套检查的重跑，最后才到 GO 1/10。
- 渲染后的 g32L 行号印证了这个顺序：gate 在 108/125 行，取锁在 128 行，GO 1/10 在 384 行。
- 沙盒 R6r–v 把渲染后的 gate 抽出来实跑：匹配 rc 0；换另一份授权 rc 1；sha 对但路径不对 rc 1；记录里没有授权字段 rc 1；记录读不出 rc 1。R6w 是静态顺序检查。
- 路径比较是严格的字符串相等：用户 GO 时的路径写法必须和 `--auth-file` 里的盒上路径完全一致，写法不同会走 exit 26（安全方向）。README S2.4 宜提示照抄记录里的路径。
- 另一道补充：DRY 和 GO 的 check 在给了授权时增加了 `R6-A-1 … == final-level1-record user_authorization` 一项，而且只在 `auth_check` 通过后才比较（P4b/N4e/N4f、R6p/q）。

### 6.4 readonly cutover 是否不受影响？——是
- 我把 #6 和本次两轮沙盒渲染出的 `t1p-cutover-g32s.sh` 做 diff（包名替换掉）：只有 `EXPECT_SCFG` / `EXPECT_PCFG` 两行不同，这两个配置 sha 含包路径，不同是正常的。
- readonly 渲染版里 `record_auth_gate`、`exit 26`、`R6-A-1` 都出现 0 次（R6x）。
- readonly 的严格 check 结果为 OK（R6d）。

### 6.5 NIT②③
- ②：正式模式缺 `--expect-r2-digest` 会拒（FRN4b）；live 包必须 `live_monitor = live-r3` 且 `check_sender_config = 1`（R6m，单测覆盖 as-is 和 CSC=0）；dep 闸的要求保留（FRN4c）。
- ③：README S1.0、S1.1、S2.1 的示例已改为 `R39-SOURCE-MANIFEST.sha256`、`target-aarch64-r3-9/…/g2-live-shadow.d`、`frozen-r3-9/g2-live-shadow`（`d63597ec…`）。沙盒 R6l 就是按这组参数冻结的，通过。
- N-5（沙盒负例副本过大）也处理了：一次 `neg/` 从 871 MB 降到 336 MB，我实测一致。

### 6.6 实际运行
| 命令 | 结果 |
|---|---|
| 在 scratchpad 副本 `rv6b/w3` 中、`cd /` 下执行 `python3 -B tests/<t>.py` | test_final_record **19/19**、test_regen_evidence **7/7**、test_monitor_live_r3 **20/20**、test_submit_probe **5/5** |
| `bash W3/staging-r3/sandbox/run-sandbox.sh rv6b/sbx` | **TOTAL expected=207 unexpected=0**，rc=0；运行前后 staging-r3（不含 out/、logs/）的 sha 不变；`find W3 -newer`（不含 reports）为空；`neg/` 336 MB |
| AST 对比三处规则，并用 8 种构造输入直接调用三个模块的函数 | 见 §6.1；`todorov` 的误拒见 §6.2 |
| 两轮渲染出的 readonly cutover 做 diff；live cutover 的 gate、取锁、GO 1/10 行号 | 见 §6.3、§6.4 |

### 6.7 本节涉及文件的 sha256
```
e5b21d8f2ae9dcdb09d7c0b094fa4cd7e337de4b183f41c6c2b921a09d8bb716  staging-r3/cutover.sh
00ddaa903be28a64962041939bd36b52dd3e2cbb5f81855b309aafecd69140de  staging-r3/tools/g32_configs.py
77e2523183ba102afd57a2680fffe91813e34aa7f26c16c1a4ddc2c32402660e  staging-r3/tools/g32_final_record.py
fb7310461dd26474943f1e80cbe441e3632cdd60ac8d37a3eee3e2701db78c25  staging-r3/tools/g32_regen_evidence.py
53baa9ac6b70db89d9af279ab09d71f9dd15804814810bdfb763890da3e29442  staging-r3/README-CUTOVER-R3.md
d4bb81c51fef8a5c7297b1b5e343d2a6d9110d39de24ae24f1d29966a14d937b  staging-r3/tests/test_final_record.py
7ff6401191f35d42d2395d8f02aa66a3316d87fa2d2449c5bb627c373bcdaff4  staging-r3/tests/test_regen_evidence.py
80fd6dc9712a8b95cda4c413152d4ac573d20c26e7d98fad68f074772f56ab02  staging-r3/sandbox/run-sandbox.sh
152e780f13a1d790641a84f1ec17477735f51f532f1267c0bf10e0fd011f1e2c  reports/R3-PACKAGING-SANDBOX.md
```
不变：`freeze.sh` `572086d6…`、`deploy-params.json` `ea96bc10…`（live 覆盖钉值仍是 TODO 占位，freeze 会拒）、`monitor_live_r3.py` `20a0570b…`、`g32_submit_probe.py` `ab41c2d3…`。
