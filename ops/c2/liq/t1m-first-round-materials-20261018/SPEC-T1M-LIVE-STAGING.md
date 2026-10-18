# 执行方式（最重要，先读）

**不要写方案、不要问、不要等批准——没有人会回复你。** 直接做到交付物全部存在、验证全部打印完。以方案或提问结束 = 不达标。**不得启动后台任务后等待唤醒。** 不得新建/修改 `conftest.py`、`pytest.ini`、`sitecustomize.py`，不得替换任何时间来源。

**本任务只生成文件、只做只读核验。绝对不做：不签名、不发送、不部署、不写任何实盘机文件、不创建生产扩展账本、不读取 key 文件内容（连 `sha256sum` 也不许对 key 跑）。** 实盘机一律只读（`cat`/`ls`/`sha256sum` 非 key 文件）。

# GOAL

为首轮真实套利生成 **sender 的生产运行配置 + 9 份证据文件 + 一份 readonly 专用扩展账本 genesis**，全部放在本工作树的新目录里，供一级逐 SHA 审后再由用户决定是否上机。字段以代码为准，不以理解为准；**任何一项取不到就写 `UNKNOWN_NEEDS_USER` 并在报告里单列，绝对不要编造、不要用占位哈希、不要用合成数据兜底。**

# 前置（必须先满足，否则停下只写报告）

`candidate-b1/` 必须已完成 (b) 改动与 pin 改动（`DELIVERY/MANIFEST.md` 与 `DELIVERY/MANIFEST-PINS.md` 都存在）。本任务第一步就是打印
`cd candidate-b1 && PYTHONPATH=src python3 -c "import arb_runtime_adapter as rt; print(rt.candidate_digest())"`
得到 `CANDIDATE_SHA`，**后面所有要钉 candidate 的地方都用这个实算值**。
一级已于 2026-10-18T08:50Z 实算为 `03e0fd71b307410a4509a2ba1db641b4d7453071ba745afda4532b407a7f7daa`（2026-10-18T09:05Z 实算；此前的 `e4a7f3f9…` 已因 S2/S3 修补而作废，不要再用）。**若你实算出的值与此不同，立刻停下，把两个值写进报告，不要继续生成任何文件**——那意味着代码被改过。
注意：跑 `candidate-b1/src` 下的模块必须设 `PYTHONPATH=src`（该目录无 `__init__.py`，且**不得**新建 `pytest.ini`/`conftest.py`）。

# 只读事实源

- 代码（字段权威）：`candidate-b1/src/arb_runtime_adapter.py`
  - `load_config`（约 247–350 行）＝配置字段；`REQUIRED_EVIDENCE`（56 行）＝9 份证据名；`_validate_evidence_doc`（约 360–432 行）＝每份证据的必检字段；`load_evidence_bundle`（约 444 行）＝清单结构；扩展账本 genesis 校验（约 865–885 行）。
  - 常量：`CONFIG_SCHEMA="t434-arb-runtime-config/v1"`、`CHAIN_ID=4663`、`AUTH_START_UTC="2026-10-14T19:38:20Z"`、`AUTH_END_UTC="2026-10-21T19:38:20Z"`、`BATCH_STOP_UTC`（pin 改动后的新值，**从代码读，不要照抄本文**）、`DAY_CAP_WEI=5e14`、`ENVELOPE_CAP_WEI=2e15`、`FLOOR_WEI=4e14`、`ARB_SINGLE_CAP_WEI=1e14`、`PROBE_SINGLE_CAP_WEI=0`、`ROLLBACK_CAP_WEI=3.9e14`、`MAX_SUBMIT_STARTED_PER_BATCH=20`、`RUNTIME_SHA256`、`R2_SENDER_SHA256`、`frozen_bridge.WETH`。
- 授权原文：`ART/ops/c2/liq/t1m-auth-r9.1-20261018T0706Z/USER-AUTH-R9.1-DRAFT.txt`（sha256 实算，应为 `2fe2ce84fffaa4d605e2c6cbcd54980bd0dce88d36d093b76f34f8e280c0ccc7`）。
- 白名单与池注册表：`ART/ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/whitelist-v3-9tokens.json`；资格包**必须用修正版**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1l-inventory-20261017T0500Z/t1m-qual-materials-fix-20261018/`（旧版 `ART/ops/c2/liq/t1m-first-round-materials-20261018/t1m-qual-materials-20261018/` 的代币原件字段口径与 `sim_assert.asset_identities()` 不符，**已作废，不得使用**）。
- 冒烟上链证据：`ART/docs/onchain-research/HANDOFF_20261016_T1J_CN.md`（tx `0x9c9d30546c070583f5819cf2c942d00a60305076`，fee 665544816000 wei，nonce→320）。确认确认数 ≥15 的原件在 ART 里自己找，找不到就 `UNKNOWN_NEEDS_USER`。
- 24h 影子：`ART/ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/would-send-events-24h.jsonl`（189 行）与 `ART/ops/c2/liq/t1m-first-round-materials-20261018/t1m-posthoc-24h-input/would-send-events-191.jsonl`（191 行，run `20261017T045044Z`）。
- POSTHOC 20 条：`ART/ops/c2/liq/t1m-first-round-materials-20261018/t1m-posthoc-24h-20261018/`（`sample.json`，BOUND 20/20、`eth_call` 20/20）。
- 实盘机（**只读**，`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151`）：生产原生账本 `/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl`（11 行，sha256 应为 `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`）；共享钱包锁 `/home/ubuntu/ohio_research/probe-wallet.lock`（代码强制该路径）。

`ART` = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`

# 交付目录 `t1m-live-staging-20261018/`（本工作树根下新建）

## 1. `runtime-config.json`（schema `t434-arb-runtime-config/v1`）

逐字段按 `load_config` 来，注意这些硬约束：
- `chain_id` 必须 `4663`；`window_start_utc`/`window_end_utc` 必须等于代码里的 `AUTH_START_UTC`/`AUTH_END_UTC`；`runtime_sha256` 等于 `ac.RUNTIME_SHA256`；`r2_sender_sha256` 等于 `ac.R2_SENDER_SHA256`。
- `caps` 必须**恰好**是 `{"day_wei","envelope_wei","floor_wei","arb_single_wei","probe_single_wei","rollback_day_wei","max_submit_started","stop_at_utc"}` 八键，值取代码常量（`stop_at_utc` = pin 改动后的 `BATCH_STOP_UTC`）。多一键少一键都会 `RUNTIME_CONFIG_LIMITS_MISMATCH`。
- `contract_address` / `owner_address` / `required_weth` 必须是严格 EIP-55 校验和形式；`required_weth` 小写须等于 `frozen_bridge.WETH`。
- `rpc_url` 必须**逐字**是 `http://172.31.20.134:8547`。
- `wallet_lock_path` 必须**逐字**是 `/home/ubuntu/ohio_research/probe-wallet.lock`。
- 以下为绝对路径（按实盘机规划，目录统一用 `/home/ubuntu/ohio_research/t1m-first-round-20261018/`）：`native_ledger_path`（＝既有生产账本原路径，不要换）、`extension_ledger_path`、`attempt_history_path`、`signer_path`、`final_level1_record_path`、`pool_registry_path`。
- `signer_path` / `signer_sha256`：**已由用户本人于 2026-10-18T08:30Z 在实盘机取得并提供，直接照抄，你不得去读 key、不得对 key 跑 sha256sum、不得试图核对这两个值**：
  - `signer_path` = `/home/ubuntu/rh/secrets/probe_key`
  - `signer_sha256` = `b2e6dfce3c12dde97dacb77964ff29777c5c01f1d9905c6537f7956cc7907eb8`
  - 用户同时报告该文件 `mode=600`、`size=65`（64 位 hex + 换行），符合 `safe_signer_factory` 的 0600 与格式要求。
- `stop_sentinels`：非空字符串列表，沿用既往已审的停令路径（在 ART 既有配置/证据里找，写明出处）；找不到写 `UNKNOWN_NEEDS_USER`。
- `approved_v3_pools`：43 个，**逐字逐序**取 `t1m-qual-materials-20261018/qualification/v3-pool-registry.json` 的 `pools`；`pool_registry_sha256` ＝ 对该注册表文件实算的 sha256；`pool_registry_path` 指向它在实盘机上的规划路径。
- `readonly_state`：`{"extension_ledger_path": …, "wallet_lock_path": …}` 两键，且两个值都必须与生产的那两个**不同**（否则 `READONLY_STATE_MUST_BE_DISTINCT`）；readonly 锁用 `/home/ubuntu/ohio_research/t1m-first-round-20261018/readonly-wallet.lock`。
- `test_only_fixture`: `false`。

## 2. `evidence/` 下 9 份证据 + `evidence-manifest.json`

清单：schema 取代码里的 `MANIFEST_SCHEMA`；`config_sha256` ＝ 对 `runtime-config.json` 实算；`candidate_sha256` ＝ `CANDIDATE_SHA`；`evidence` 为 9 键，每键 `{path, sha256}`（path 用实盘机规划绝对路径，sha256 实算）。

| 证据 | 必检字段（按 `_validate_evidence_doc`） | 数据来源 |
|---|---|---|
| `onchain_smoke` | `confirmations`≥15、`transaction_hash` 合法 | 10/16 冒烟 tx；确认数要有原件支撑，无则 `UNKNOWN_NEEDS_USER` |
| `six_hour_would` | `duration_seconds`≥21600、`non_tax_net_positive_count`≥3 | 24h run `20261017T045044Z`（实算时长与净正条数） |
| `posthoc_lite` | `would_count`>0、`net_positive_count`、比值≥0.70、`calldata_bridge_records` 条数＝`would_count` 且能过 `verify_posthoc_records` | `t1m-posthoc-24h-20261018/sample.json` 的 20 条。**先读 `verify_posthoc_records` 的实现**，按它要求的字段造每条记录，不要猜 |
| `independent_review` | `author_id`≠`reviewer_id`、`reviewed_candidate_sha256`＝`CANDIDATE_SHA` | **本任务不得自己填 verdict**：生成骨架，`reviewer_id` 留 `UNKNOWN_NEEDS_USER`，由非作者独审后补 |
| `readonly_review` | 同上 | 同上，等实盘 readonly 跑完后补 |
| `arb_ledger_extension_approval` | `allow_schema_create` true、`allow_arb_events` true、`source_native_ledger_sha256` 非空 | R9.1 "扩展账本"段授权；`source_native_ledger_sha256` ＝ 生产账本实算 SHA |
| `user_batch_authorization` | `scope`="T566_R7_BATCH"、`authorized_candidate_sha256`＝`CANDIDATE_SHA`、`max_submit_started`=20、`max_probe_attempts`=0、`caps_wei` 恰好六键（见代码 `required_caps`）、`batch_stop_utc`/`window_start_utc`/`window_end_utc` 等于代码常量、`authorization_text_path`＋`authorization_source_sha256`（＝R9.1 实算 SHA，须等于 pin 改动后代码里的 `R7_USER_AUTH_SHA256`） | R9.1 |
| `signer_reference` | `signer_path`＝config 的、`signer_sha256`＝config 的、`owner_address`＝owner | 与 config 同源；若 config 里是 `UNKNOWN_NEEDS_USER` 则此处同样 |
| `host_config_approval` | `rpc_url_sha256`=sha256(rpc_url 字节)、`config_sha256`、`approved_rpc_host`=rpc_url 的 hostname、`wallet_lock_path_sha256`、`native_ledger_path_sha256`、`extension_ledger_path_sha256`（均为对**路径字符串**的 sha256） | 全部由 config 实算 |

另：代码里 `_verify_evidence_source_files` 与 `SOURCE_FIELD_REQUIREMENTS`（约 62 行起）对部分证据另有 `source_files` 要求——**先读这两处，按它要求补齐**，不要漏。

## 3. `readonly-extension-ledger.jsonl`（只给 readonly 用）

按扩展账本 genesis 校验（约 865–885 行）造**恰好一条** `import` 事件：`schema`＝代码 `EXT_SCHEMA`、`seq`=0、`previous_event_sha256`=null、`event_sha256`＝对去掉该字段后的 canonical JSON 实算、`event`="import"、`source_native_schema`＝`ac.NATIVE_WEI.LEDGER_SCHEMA`、`source_ledger_sha256`／`source_last_event_sha256`／`source_summary_sha256`／`attempt_history_sha256`／`attempt_counts`／`submit_started_counts={"arb":0,"probe":0}` 全部由**真实生产账本**算出。
算这些值必须用 `candidate-b1/src` 里的冻结函数（`verify_native_ledger`、`_state_summary` 等）对**本地复制**的生产账本跑，**不要自己重写算法**。生产账本本地副本放 `t1m-live-staging-20261018/inputs-readonly/rh-native-wei-ledger.jsonl`（从实盘机只读拷回，实算 SHA 必须等于 `b1a09072…`）。
`attempt_history_path` 指向的文件实盘机上**不存在**：先在 ART 与实盘机只读找它的既有产出或生成方式（`native_ledger_rebuild.py` 是冻结件，可读其接口但不要运行写入模式）；找不到就把该项写 `UNKNOWN_NEEDS_USER` 并在报告里单列——这会是上机前的阻塞项。

## 4. `STAGING-PLAN.md`（中文，≤120 行）

- 实盘机目标目录树与每个文件的规划绝对路径 + 实算 SHA（**只写计划，不要真的上传**）。
- `r7_batch.py --mode readonly` 的**逐字 argv**（9 个必填参数都给出规划路径），并注明这条命令由用户本人在实盘机敲。
- 一张"还缺什么"表：每个 `UNKNOWN_NEEDS_USER` 一行，写明缺的是什么、为什么你取不到、建议由谁怎么取。
- 顺序依赖说明：代码定稿 → `CANDIDATE_SHA` → 本包 → 独审/readonly 两份证据补齐 → 一级终审记录 → 用户发。

## 5. `SHA256SUMS`：覆盖包内全部文件（路径相对包根）。

# 约束

只在 `t1m-live-staging-20261018/` 下创建文件；不改任何既有文件；只用 Python 3 标准库；前台串行；不跑写入性 git；实盘机只读；**不得发明任何哈希、地址、确认数、时长、计数**——每个数都要能指到你保存或读取的文件。

# 验证（stdout 末尾原样打印）

1. `CANDIDATE_SHA` 实算值。
2. R9.1 文件实算 sha256，与 pin 改动后代码里的 `R7_USER_AUTH_SHA256` 逐字对照（相等/不相等都要打印）。
3. 用 `candidate-b1/src` 的 `load_config` **离线实跑**本包的 `runtime-config.json`（`python3 -c` 里 `sys.path.insert`），打印结果或 `GateFailure` 码。若因 `UNKNOWN_NEEDS_USER` 字段而失败，打印该码并说明是哪个字段造成的——**这是预期结果，不是失败**。
4. 逐份证据按 `_validate_evidence_doc` 离线自检，打印 9 行 `EVIDENCE <name> OK|<GateFailure 码>`。
5. 本地生产账本副本实算 SHA，与 `b1a09072…` 对照。
6. `cd t1m-live-staging-20261018 && shasum -a 256 -c SHA256SUMS | grep -vc ': OK$'` 为 0。
7. 所有 `UNKNOWN_NEEDS_USER` 出现位置：`grep -rn "UNKNOWN_NEEDS_USER" t1m-live-staging-20261018/ | wc -l` 与逐行列出。
8. `git status --porcelain`
