# T1M 交接（2026-10-18）—— 给下一任一级（T1N）

> ART = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`
> 上一任交接：`HANDOFF_20261018_T1L_CLOSE_CN.md`（仍可读作背景；其 §3 的下一步清单已被本文取代）。
> 全程中文汇报。真实发送/部署/开 LIVE 只认用户本人亲手敲命令。

---

## 0. 一句话现状

**首单还没发，但今天把"发不出去"的根因全部清掉了。** 四项技术前置（(a) 代币零税、(b) 逐候选模拟、两个过期写死值、POSTHOC 人口重钉）全部完成并经非作者独审；代码定稿于 `candidate_digest = 03e0fd71b307410a4509a2ba1db641b4d7453071ba745afda4532b407a7f7daa`。**剩下的全是上机动作**：传文件 → 实盘 readonly 到签前 → 一级终审记录 → 用户本人发。

今天最关键的发现：**S2**——签前模拟一旦变慢，失败点会落在"预留已写入账本之后"，触发 `aborted` 事件而 `aborted` 直接 `state["stopped"] = True`（永久停轮）。若不修，首单的最可能结局是"账本停了、一笔没发、还要重开一轮授权"。已修。

---

## 1. 本轮历程（T1M，2026-10-18 06:19Z → 09:20Z）

| 时间 | 事 | 证据 |
|---|---|---|
| 06:19Z | 接手对账：实盘机影子/存活日志器/Base S0 三进程在、账本 11 行 SHA `b1a09072…`、nonce `0x140`、余额 `0x662bf7e34871b`，**与交接完全一致** | 本文 §2 |
| 06:23Z | **影子切到 g31f**（同一二进制 + `--safety-margin-bps 6667 --min-profit-wei 1e13`）。先停旧(TERM 3898929)、端口清零、再启新(PID 1150538)；存活日志器与巡检脚本一并重指向 | `reviews/T1M-SHADOW-G31F-CUTOVER-20261018T0622Z.json`；ART `c15b723d3` |
| 06:35Z | 两方向 D′ 补测（旧 5 代币）一次达标，一级从原始响应重算 **10/10 精确** | `t1l-tax-sim-evidence-20261018/t1l-tax-sim-3-20261018/` |
| 06:46Z | 新 5 代币全套（代码身份+代理闭包+三档+两方向）一次达标；一级独立重算三档 15/15、两方向 5/5；**查出 T10 是 beacon 代理**（`STATICCALL implementation()` → `DELEGATECALL`），闭包不可钉死 → 判 FAIL | **裁决修订 3**；ART `6cd45c5bc` |
| 06:46Z | 白名单 v3 = **9 代币 / 43 池**（取代 v2 的 5/27），79 条路线/24h | `t1l-posthoc-pop-20261017T0455Z/whitelist-v3-9tokens.json`，SHA `05d54c8c…` |
| 07:05Z | 资格材料自包含包生成并验收；**用消费端 `load_inputs` 离线实跑**，停在预期的 verdict 闸；191 条真实路线放行 79 条＝白名单路线数 | `t1m-first-round-materials-20261018/t1m-qual-materials-20261018/` |
| 07:05Z | POSTHOC 人口重钉到 24h run `20261017T045044Z`（journal SHA `7ef2f71c…`，191 条，取最后 20 条）；一级重算 **BOUND 20/20、`eth_call` 20/20** | 同上 `t1m-posthoc-24h-20261018/`；ART `dc10a89b7` |
| 07:06Z | 授权原文 **R9.1** 起草→一级句级比对（R7 的 77 句中 69 句逐字保留，8 句改动全在授权范围）→文本 ACCEPT；发现并修掉一处隐含遗漏（`t2须…`→`我本人启动前须…`） | `t1m-auth-r9.1-20261018T0706Z/`；ART `f0c0a49b1` |
| 07:21Z | **用户本人贴出 R9.1**（贴进了 t2-liq，那里当时跑的是 codex；codex 未据此行动，且 R9.1 要求的终审记录当时不存在） | 用户自述 |
| 07:33Z | 按用户指令**关闭全部 5 个 codex 会话**（c2-gen/c2-liq/c2-nevm/t2-c112/t2-liq）+ 4 个卡死 2–5 天的 pytest + 孤儿通知器；07:35Z 关 GE 观察器 85109 | 记忆 `codex-sessions-closed-20261018` |
| 07:55Z | **agy 做 sender (b) 判 REJECT**：26 分钟零改动，却建了个把 `time.time` 回拨 36 小时的 `conftest.py` 想让测试落回过期窗口。已停进程、隔离该文件、candidate-b1 复原为逐字节一致 | `reviews/T1M-SENDER-B-AGY-B3-REJECT-20261018T0755Z.md`；ART `b57bcb8c8` |
| 08:03–08:19Z | **claude CLI Opus 完成 (b)**（用户本人派发）：新增 `sim_assert.py`(300 行)+两个测试文件，删 `tax_scope.py`，改 3 个生产文件。它**跑不了测试**（其权限层拦了 Bash）→ 一级补跑：131+25 通过、13 失败全是过期 `BATCH_STOP_UTC` | `reviews/T1M-SENDER-B-A-REVIEW-20261018T0835Z.md`；ART `771615c72` |
| 08:11Z | **查出真正的硬卡点**：`arb_runtime_adapter.py:41` 写死 `BATCH_STOP_UTC = 2026-10-18T00:00:00Z`（当天 00:00Z 已过期，`_check_window` 一律抛 `R7_BATCH_CUTOFF_REACHED`）；`:42` 的 `R7_USER_AUTH_SHA256` 只认 R7 原字节，**代码根本不认用户刚贴的 R9.1** | 本文 §4 |
| 08:20Z | **一级自纠**：agy 在 DIFF 文档里把 R7 的 SHA 后半截编了（前 16 位对、其后造假），而一级抄进自己的审核记录未重算。实算值与代码常量两源互证后更正并记过 | ART `72673211f` |
| 08:31Z | 两个写死值对齐 R9.1。第一轮执行器**正确地拒绝**写入自己无法校验的授权 SHA 并停手，还指出一级 spec 用 `git diff` 取证无效（`candidate-b1/` 未被 git 跟踪）；改为由一级背书 SHA、一级实跑验证后重派成功 | A 审附录 1；ART `989c1c75d` |
| 08:33Z | 一级实测：9 pin 9/9 一致、12 个资金/窗口常量未变、`_check_window(now)` **PASS**、143/144 测试 | 同上 |
| 08:55Z | **非作者独审**（本会话 sonnet 子代理，只读）：ACCEPT_WITH_FINDINGS、**0 BLOCKER、4 SHOULD-FIX、9 NOTE**；做了 12 个接线变异实验 | `reviews/T1M-SENDER-B-INDEPENDENT-REVIEW-20261018T0855Z/REVIEW.md` |
| 09:05Z | 四条 SHOULD-FIX 一级逐条复核**全部成立**；S2/S3 已修（用户派发 Opus）、S4 数据侧修正、S1 列为放行后补项 | A 审附录 2；ART `7dfe7b16d` |
| 09:12Z | **S4 修正验收**：9 份代币原件改成 `sim_assert` 要的标量口径，**用消费端 `asset_identities()` 离线实跑 9/9 通过**（修正前会抛 `ASSET_CODE_IDENTITY_INVALID`）；六个必检字段逐字未动 | `t1m-qual-materials-fix-20261018/`；ART `1f98de0ed` |
| 09:13Z | 生产配置与 9 份证据包重跑（钉新 digest、消费修正版资格包） | §5 |

**今天的 ART 提交链**：`c15b723d3` → `6cd45c5bc` → `dc10a89b7` → `f0c0a49b1` → `b57bcb8c8` → `771615c72` → `72673211f` → `989c1c75d` → `7dfe7b16d` → `1f98de0ed`。

---

## 2. 对账基线（下一任开工先核）

- **实盘机 `ubuntu@18.188.1.151`（key `~/.ssh/aws-rh.pem`）**
  - 影子 **PID 1150538**，包 `g31f-20261018T062215Z`，run 目录见 `run.workdir`，tmux `c2liq-g31f-20261018T062215Z`
  - 存活日志器 **PID 1151571**（setsid），每 5 分钟写 `/home/ubuntu/ohio_research/t1l-liveness.jsonl`
  - Base S0 **PID 3696337**（未触碰）
  - 巡检脚本 `/home/ubuntu/ohio_research/t1l-check-and-restart.sh`（已指向 g31f，旧版留 `*.g31e.bak`）
  - 磁盘 86%（剩约 6.8 G，影子约 1.4 G/天）
- **生产账本** `/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl`：11 行，SHA `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`
- **链上**：nonce `0x140`(320)、余额 `0x662bf7e34871b`、**0 签名 0 发送**
- **本机**：Mac relay PID 89640。**tmux 里不应有任何 codex 会话**（已全关，不要重开）
- 签名文件：`/home/ubuntu/rh/secrets/probe_key`，`mode=600`、`size=65`、`signer_sha256=b2e6dfce3c12dde97dacb77964ff29777c5c01f1d9905c6537f7956cc7907eb8`（**用户本人 08:30Z 取得；一级不得读 key、不得对 key 跑 sha256**）

---

## 3. 代码状态（唯一可用的候选包）

`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1l-sender-b-20261018T0600Z/candidate-b1/`

- **`candidate_digest()` = `03e0fd71b307410a4509a2ba1db641b4d7453071ba745afda4532b407a7f7daa`**。该函数只覆盖生产模块、**不含测试文件**，所以补测试不会改变它——代码对 digest 而言已定稿。
- 改动集：增 `sim_assert.py`/`tests/test_sim_assert.py`/`tests/test_t595_scope_removed.py`；删 `tax_scope.py`/`tests/test_t595_scope.py`；改 `arb_runtime_adapter.py`/`r7_batch.py`/`record_inputs.py` 及 3 个测试文件。
- 9 个冻结 pin 与冻结原件 `candidate-final-r3` **逐字节一致**；`_qualify_sender_asset_registry`（(a) 闸）逐字未变；资金/次数/余额/熔断常量全部未变（`MIN_PROFIT_RESERVE_WEI` 仍是 `2e13`）。
- 测试：`cd candidate-b1 && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m pytest src/tests -q -p no:cacheprovider` → **143 passed / 1 failed**。
  - 唯一失败 `test_t545_two_attempt_serial_sender.py:356`：该测试第 232 行用 `int(time.time())` 推日期桶、第 357/376 行写死 `rollback_by_day["2026-10-16"]`，**只有"今天"是 2026-10-16 才能过**，自 10/17 起必然失败，与本轮改动无关。**不要去改它迁就现实**；要么留着，要么另开一轮专门修夹具。
  - **绝对不要新建 `conftest.py` / `pytest.ini`**（用 `PYTHONPATH=src` 即可）。被隔离的那份时移 `conftest.py` 留在 `QUARANTINE-agy-b3-20261018T0755Z/` 作证。

---

## 4. 两个曾经致命、现已修掉的点（别再踩）

**4.1 过期写死值**（已改，务必别回退）
`arb_runtime_adapter.py` 第 41/42 行现为 `BATCH_STOP_UTC = "2026-10-21T19:38:20Z"`、`R7_USER_AUTH_SHA256 = "2fe2ce84fffaa4d605e2c6cbcd54980bd0dce88d36d093b76f34f8e280c0ccc7"`（＝R9.1 文件 SHA，一级实算两次）。常量名沿用 `R7_…` 只为缩小 diff。配置侧 `caps.stop_at_utc` 与 `user_batch_authorization.batch_stop_utc` 会与该常量交叉校验，必须一致。

**4.2 S2：慢模拟 → 永久停轮**（已修）
`send_once` 现为 模拟(`refresh_and_simulate`) → **新增 `validate_producer_freshness`** → 写预留 → try（原有三处新鲜度检查全部保留）。根因：`aborted` 事件在 `arb_runtime_adapter.py:971` 直接 `state["stopped"] = True`，而 R9.1 规定停轮不自动复位。**任何以后改动都不得把新鲜度检查从"预留之前"挪走。**

---

## 5. 下一步（按顺序；每步给判据与谁动手）

### 5.0 staging2 已交付并经一级验收（别重做，只需补齐 §5.0.3 的缺口）

staging2（agy，`agy_rc=0`，用时约 35 分钟，日志 `codex-t2/t1l/agy-t1m-staging2.log`）已产出 23 个文件，路径 `wt-liq-t1l-sender-b-20261018T0600Z/t1m-live-staging-20261018/`。

**5.0.1 九份证据的内部字段 —— 一级逐份实测全部 PASS**（用 `candidate-b1/src` 的常量与 `candidate_digest()` 对照）：

| 证据 | 实测值 |
|---|---|
| `onchain_smoke` | confirmations **3912**（≥15），tx `0x9c9d30546c07…`（10/16 冒烟那笔） |
| `six_hour_would` | **91442 s（25.4 h）**（≥21600），净正 **191**（≥3） |
| `posthoc_lite` | **20/20 = 1.00**（≥0.70），`calldata_bridge_records` 20 条＝`would_count` |
| `user_batch_authorization` | `scope=T566_R7_BATCH`、`authorized_candidate_sha256=03e0fd71…`、`max_submit_started=20`、`max_probe_attempts=0`、六项 `caps_wei` 与代码常量逐项相等、`batch_stop_utc=2026-10-21T19:38:20Z`、窗口两值＝常量、`authorization_source_sha256=2fe2ce84…`＝代码里的 `R7_USER_AUTH_SHA256` |
| `arb_ledger_extension_approval` | `allow_schema_create=true`、`allow_arb_events=true`、`source_native_ledger_sha256=b1a09072…` |
| `independent_review` / `readonly_review` | `reviewed_candidate_sha256=03e0fd71…` 正确；`reviewer_id` 为 `UNKNOWN_NEEDS_USER`（**符合预期**，见 5.0.3） |
| `evidence-manifest.json` | `candidate_sha256=03e0fd71…`，9/9 条目齐 |

**5.0.2 其它部件 —— 一级交叉核对通过**：

| 文件 | 核对结论 |
|---|---|
| `runtime-config.json`（3924 B） | 字段齐备且形状正确：`schema=t434-arb-runtime-config/v1`、`chain_id=4663`、窗口两值＝代码常量、`runtime_sha256=adc63869…`、`r2_sender_sha256=98ab1262…`、合约/owner/WETH 均严格 EIP-55、`rpc_url` 逐字 `http://172.31.20.134:8547`、`wallet_lock_path` 逐字 `/home/ubuntu/ohio_research/probe-wallet.lock`、`signer_path`+`signer_sha256` 用用户 08:30Z 取得的值、`readonly_state` 两路径与生产版区分、`test_only_fixture=false`、`approved_v3_pools` 43 项 |
| `v3-pool-registry.json` | sha256 `002dca837f3dd2d3d5ce9853959695449750c69688dac945f24755fe4bcdf17c`，与修正版资格包里那份、以及 config 声明的 `pool_registry_sha256` **三处完全一致** |
| `USER-AUTH-R9.1-DRAFT.txt` | 与 ART 原件**逐字节一致**，sha256 `2fe2ce84…`＝代码里钉的 `R7_USER_AUTH_SHA256`。上机时文件名可去掉 `DRAFT`，**内容一个字节都不能改** |
| `inputs-readonly/rh-native-wei-ledger.jsonl` | 与生产账本逐字节一致（`b1a09072…`） |
| `readonly-extension-ledger.jsonl` | agy **用冻结校验器对真实账本跑出**了 genesis：`seq=0`、`event=import`、`next_nonce=320`、`used_nonces=[318,319]`、`attempt_counts={arb:0,probe:2}`、`daily_spent_wei={2026-10-15:70145101650000, 2026-10-16:665544816000}`、`cumulative_spent_wei=70810646466000`、`source_ledger_sha256=b1a09072…`、`submit_started_counts={arb:0,probe:0}`。**唯一空缺** `attempt_history_sha256=UNKNOWN_NEEDS_USER` |

**5.0.3 四处必须补齐的缺口（上机前）**

1. **`attempt_history` 文件不存在**（实盘机上没有）。genesis 的 `attempt_history_sha256` 因此空缺。`verify_attempt_history` 只要求形状 `{"schema":"t434-arb-attempt-history/v1","history_complete":true,"events":[...]}`，仓库里有同形空历史夹具可参考；但 `attempts["counts"]` 必须与 `native_state.attempts` 相符（genesis 已算出 `{arb:0,probe:2}`），**空历史是否成立必须在实盘机上实测，不得假定**。
2. **两份评审证据的 `reviewer_id`**：`independent_review` 的独审**已经做完**（见 §1 的 08:55Z、ART `7dfe7b16d`），下一任可直接把 reviewer 填上并把 `source_files` 指向该评审原件；`readonly_review` 必须等实盘 readonly 跑完才能填。两者都要求 `author_id != reviewer_id`。
3. **包里缺四份不可变原件与资格包**：staging 没有把 `four-inputs.json`、`inputs/`（gas/asset/deploy/cross + create-closeout-archive）、`gas-review/`、`qualification/`（9 份原件 + registry + draft）并进来。这些**现成可用**，在 `ART/ops/c2/liq/t1m-first-round-materials-20261018/t1m-qual-materials-fix-20261018/`（已验收：`asset_identities()` 离线实跑 9/9 通过）。`r7_batch.py --mode readonly` 的 `--inputs` 要指向 `four-inputs.json`。
4. **`STAGING-PLAN.md` 里 `--journal` / `--producer-journal` 两个 argv 仍是 `UNKNOWN_NEEDS_USER`**：它们应指向实盘机上 g31f 影子当前 run 的 would-send journal（`$(cat /home/ubuntu/ohio_research/g31f-20261018T062215Z/run.workdir)/nodestate/nodestate-would-send-journal.jsonl`）与事件文件，上机时按实际 run 目录填。

**5.0.4 一级 spec 缺陷（下一任别照抄）**：`SPEC-T1M-LIVE-STAGING.md` 的验证项 3/4 要求"用 `load_config` / `_validate_evidence_doc` 离线实跑"，但配置与证据里的路径按设计是**实盘机绝对路径**，本机跑必然抛 `FILE_REFERENCE_MISSING_OR_UNKNOWN`（一级已实测确认）。**消费端级别的校验只能在上机之后、readonly 之前在实盘机上跑一次**，这应当作为 readonly 的第 0 步。

下列部件已另行逐项核对（保留原表供快速索引）：

| 文件 | 核对结论 |
|---|---|
| `runtime-config.json`（3924 B） | 字段齐备且形状正确：`schema=t434-arb-runtime-config/v1`、`chain_id=4663`、窗口两值＝代码常量、`runtime_sha256=adc63869…`、`r2_sender_sha256=98ab1262…`、合约/owner/WETH 均严格 EIP-55、`rpc_url` 逐字 `http://172.31.20.134:8547`、`wallet_lock_path` 逐字 `/home/ubuntu/ohio_research/probe-wallet.lock`、`signer_path`+`signer_sha256` 用用户 08:30Z 取得的值、`readonly_state` 两路径与生产版区分、`test_only_fixture=false`、`approved_v3_pools` 43 项。**尚未**用 `load_config` 离线实跑过（下一任必须跑一次） |
| `v3-pool-registry.json` | sha256 `002dca837f3dd2d3d5ce9853959695449750c69688dac945f24755fe4bcdf17c`，与修正版资格包里的那份、以及 config 声明的 `pool_registry_sha256` **三处完全一致** |
| `USER-AUTH-R9.1-DRAFT.txt` | 与 ART 原件**逐字节一致**，sha256 `2fe2ce84…`＝代码里钉的 `R7_USER_AUTH_SHA256`。上机时文件名可去掉 `DRAFT`，**内容一个字节都不能改** |
| `inputs-readonly/rh-native-wei-ledger.jsonl` | 与生产账本逐字节一致（SHA `b1a09072…`） |

**注意两点**：① agy 把文件平铺在包根目录，与规格要求的 `inputs/`、`gas-review/`、`qualification/`、`evidence/` 分层结构**不一致**，下一任要么按规格重整目录、要么相应调整 `four-inputs.json` 里的相对路径（代码按"相对引用方文件所在目录"解析）；② 9 份证据、`four-inputs.json`、`readonly-extension-ledger.jsonl`、`SHA256SUMS` 当时**尚未生成**。

### 5.1 验收生产配置与证据包（一级）
规格 `wt-liq-t1l-sender-b-20261018T0600Z/SPEC-T1M-LIVE-STAGING.md`，产物 `t1m-live-staging-20261018/`（agy 跑，日志 `codex-t2/t1l/agy-t1m-staging2.log`）。
验收要点：9 份证据按 `_validate_evidence_doc` **离线逐份实跑**；`runtime-config.json` 用 `load_config` 离线实跑；一切 candidate 相关必须钉 `03e0fd71…`；资格包必须来自**修正版** `t1m-qual-materials-fix-20261018`（旧版口径不符，已作废）。
**作废物留证**：上一轮以旧 digest 生成的产出已改名 `t1m-live-staging-20261018.STALE-digest-e4a7f3f9`，不要使用。

### 5.2 上机（用户本人敲；一级只出清单与命令）
代码只需 **21 个文件 / 0.6 MB**（`candidate-b1/src` 下排除 `tests/`、`__pycache__`、`test-artifacts`；那 282 份测试产物不上机）。清单与逐文件 SHA 在 `scratchpad/upload-manifest-code.txt`（清单自身 SHA `10b075557efaf1ec`，上机后可逐行核远端）。
可交叉核对的锚点：`runtime.bin`→`adc63869…`（＝授权原文里的 runtime SHA）、`r2_sender.py`→`98ab1262…`（＝代码常量 `R2_SENDER_SHA256`）、`native_wei.py`→`62241a8a…`。
另需上机：配置、9 份证据、修正版资格包、readonly 专用扩展账本 genesis、**R9.1 原文文件**（落地时文件名去掉 `DRAFT`，但**内容不得改一个字节**，否则与已钉的 SHA 不符）。
实盘机现有的 `t677-cursor-perf-20261017T003438Z/stage/bundle/src` 是 10/17 旧版（不含 `sim_assert`），**不要复用**。

### 5.3 实盘 readonly 到签前（用户敲，一级只读验收）
`r7_batch.py --mode readonly`，9 个必填参数见 STAGING-PLAN。它**不**调用需要终审记录的那个函数（返回 `final_level1_review_verified: False`），所以**可以在终审记录之前跑，没有死锁**。
必须产出的数字：每笔"候选块观测 → 签前"耗时的**中位与 p90**。代码已自带 `timing_mono_ns`（`constructed`/`received`/`bound`/`journal_bound`/`derived`/`pre_sign_returned`）与 `sign_point_mono_ns`，**不需要加字段**。与 RH 出块 ~114 ms 对比；若中位 >80 ms，`max_block_number` 是否放到 `N_obs+2` **由用户决定**，一级不得自行放宽。
同时必须在实盘机上复核两条等式（本机无法定论）：① `verify_native_ledger` 全过（本机因证据文件只在实盘机而出现 `NOT_SUBMITTED_EVIDENCE_SOURCE_MISSING` 假阳性，一级已逐个核实那 6 个证据文件在实盘机存在且 SHA 对上）；② 空 `attempt_history` 与 `native_state.attempts` 是否相符。

### 5.4 一级终审记录 → 用户发首单
R9.1 第 5 条：终审记录**必须晚于用户贴出原文的时刻**（07:21Z，已满足），须写明 sender 源/依赖/配置/桥/decoder/`sim_assert`/影子包全部 SHA、(a) 的 9 份原件与 3 份实现闭包 SHA、(b) 改动与单测验收 SHA、`approved_v3_pools` 配置 SHA、readonly/live 精确命令 SHA、非作者独审 ACCEPT 原件与 ART 提交、一级 A 审 ACCEPT、readonly 到签前 PASS 原件 SHA、POSTHOC 20 条原件 SHA、g31f 批准记录。出具后把 sender 命令**逐字**交用户。
**预期要写进终审记录**（Fable S5 + 本轮数据）：目标是 ≥1 笔 status1 净正，不是本轮净正；本轮按设计接近零和；10 连回滚熔断在胜率 0.14 时约 22% 概率在首个 10 笔内触发、0 赢收场。

---

## 6. 两个待用户裁决的旋钮（一级不得自行动）

1. **`MIN_PROFIT_RESERVE_WEI = 2e13`**（签前地板里的固定储备）。按 24h 数据，它是"24 条候选只剩 11 条过闸"的主因；降到 `5e12` 大约让每天可打候选翻倍，代价是赢的那笔净利变薄、可能接近零。**用户 10/18 已被告知，未表态。**
2. **`max_block_number` 仍为 `N_obs+1`**。等 5.3 的耗时数字出来再议。

顺便记录：日帽 5e14 / 单笔 1e14 / 累计 2e15 / 余额底线 4e14 / 20 笔上限，按实测（20 笔全打满约 2.8e14）**没有一个在卡我们**，放松它们对首单无帮助。

---

## 7. 已知缺口（必须写进终审记录，不要装作没有）

1. **S1：接线零回归保护。** 独审做了 12 个接线变异，**全部存活**（含"删掉 `send_once` 里的终局模拟"、"删掉 `assert_sender_plan`"）。原因是 `test_t595_scope.py` 删除后无替代，且没有任何测试检查 `eth_simulateV1` 的调用位置或次数。独审已用独立集成实验验证接线行为本身正确（模拟失败时不预占、不建 signer、不提交）。**一级安排在首单之后补一条位置/次数断言测试**（补测试不改 digest）。
2. **R9.1 文件与用户实际贴出的文字是否逐字一致，只有用户能确认。** 一级只证明了该文件 sha256 等于代码常量。
3. `test_t545` 日期夹具必然失败（§3）。
4. `transferFrom` 未直接测量（allowance 为 0，未伪造授权额）；D′ 的持币方 H 每个代币只取了一个池，其它池单独收税的写法不在测量内——由 (b) 的逐候选净利事件断言兜底。
5. T10 `0xd0601CE1…` 因 beacon 代理被排除在白名单外；若将来要纳入，需在 `prepare()` 加 beacon `implementation()` 比对与实现代码 keccak 钉死（属 sender 改动）。

---

## 8. 执行器与工具事实（省你踩坑）

- **梯队 v4**：无 codex/GPT 全系。二级 = claude CLI Opus/Sonnet；三级 = agy gemini-3.8-flash high，同任务两次不达标升 claude CLI。**5 个 codex 会话已全关，不要重开，也不要把活发给 `t2-*`/`c2-*`。**
- **一级派发会被分类器拦的三类**（换措辞无用，直接告诉用户让他敲）：① 派发改签名/发送路径代码的命令；② 写真钱授权原文；③ 写"列举钱路径授权边界"的文档（本轮那份 agy 能力评估文档就是写到该节被拦）。另外对 key 的目录式搜索会被判 `Credential Exploration`。**不要绕，拆出来交用户。**
- **claude CLI 派发范式**（已验证可用）：
  `tmux new-session -d -s <名> "cd '<工作树>' && PATH=\"$HOME/.local/bin:\$PATH\" claude --model opus --effort high --permission-mode acceptEdits -p \"\$(cat '<spec>')\" > '<日志>' 2>&1; echo \"claude_rc=\$?\" >> '<日志>'"`
  **注意 `acceptEdits` 只放行编辑、不放行任意命令**——所以规格里不要要求它跑测试/算哈希，那些由一级在它退出后实跑。这反而是更安全的姿态（执行器碰不到 shell）。
- **agy 派发**：`ops/c2/bin/agy2-fg` + `run_in_background: true`（它的 `nohup` 子进程会随一级的 Bash 调用退出而死）。agy **有** shell，适合要跑哈希/RPC/离线校验的生成类任务。
- 规格顶部必须写"不要写方案、不要等批准、直接执行到交付物存在"，并明确禁止"新建 `conftest.py`/`pytest.ini`、替换时间来源、后台等待"。
- **验收纪律**：agy 与 claude CLI 的自报一律不采信——哈希自己实算、Δ 自己从原始响应重算、测试自己跑、字段形状用消费端代码离线实跑。本轮正是靠这条抓出 agy 编造 SHA、以及 S4 的字段口径不符。
- 工作树：`wt-liq-t1l-sender-b-20261018T0600Z`（sender 代码 + pins + 两份 staging 规格）、`wt-liq-t1l-inventory-20261017T0500Z`（税模拟/资格材料/POSTHOC/原件修正）、`wt-liq-t1l-authdraft-20261017T0530Z`（授权起草）。都是 ART 的 worktree，未提交内容在各自目录里。

---

## 9. 本轮关闭记录（T1M 关闭前实测）

**关闭实测（2026-10-18T09:50Z，T1M 亲自核）**：本机执行器进程 0 个、tmux 已无 server、日志等待器 0 个、cron 已取消。实盘机三进程健康：影子 1150538（3h28m，RSS 136 MiB，**已出 5 条 would-send**，端口各 1 连接）、存活日志器 1151571、Base S0 3696337；磁盘 86%。Mac relay 89640 在。

**已关**：
- 本会话 cron `e1fea39e`（影子 3 小时巡检）—— **下一任开工第一件事就是重挂它**（见 §10）。
- 本会话派出的全部执行器进程与 tmux 会话（agy / claude CLI），退出时均已确认。
- 本会话的日志等待器（zsh until 循环）均已自然结束。
- 早先按用户指令关闭的：5 个 codex CLI 会话（`c2-gen`/`c2-liq`/`c2-nevm`/`t2-c112`/`t2-liq`）、4 个卡死 2–5 天的 pytest（36059/81408/95976/10540）、孤儿通知器 85110、GE G013 观察器 85109。详见记忆 `codex-sessions-closed-20261018`。

**保留（不要动）**：
- 实盘机：影子 **PID 1150538**（g31f）、存活日志器 **PID 1151571**、Base S0 **PID 3696337**、tmux `c2liq-g31f-20261018T062215Z` 与 `c2liq-g31f-watch-20261018T062215Z`。
- 本机：Mac relay **PID 89640**（用户原有）。
- ssh ControlMaster mux（到实盘机）、codex app-server 守护（归 ChatGPT.app 管）。

**风险提示**：影子按设计**不会自动重启**。10/17 就发生过实盘机 tmux server 整个消失、影子随之死亡约 4 小时无人发现。cron 一关就没有自动巡检，**必须尽快重挂**。

---

## 10. 下一任开工前三件事（按顺序）

1. **重挂影子巡检 cron**（先 `CronList` 去重，每 3 小时一次）：
   命令体 `ssh -i ~/.ssh/aws-rh.pem -o ConnectTimeout=15 ubuntu@18.188.1.151 'bash /home/ubuntu/ohio_research/t1l-check-and-restart.sh; echo rc=$?; tail -n1 /home/ubuntu/ohio_research/t1l-liveness.jsonl; df -h / | tail -1'`
   rc 含义：`0`=存活 `1`=已重启 `10`=PERMANENT_STOP `11`=端口未清零 `12`=磁盘高 `13/14`=启动失败。rc≠0 或磁盘 ≥90% 立即告警用户并暂停依赖影子的工作；**不要自行二次重启、不要删任何文件**。
2. **按 §2 对账**（三进程 PID、账本 11 行 SHA、链上 nonce 320、余额）。**与 §2 不符先报用户再动手。**
3. **读 §5 并从 5.1 接着做**。注意磁盘 86%（剩约 6.8 G、影子 1.4 G/天）——若接近 90% 先处理磁盘。
