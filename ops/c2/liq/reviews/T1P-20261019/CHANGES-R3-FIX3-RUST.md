# CHANGES-R3-FIX3-RUST（T1P 上线前小修轮 FIX3 · Rust 部分 R3-1…R3-7 · 二级执行器交付）

日期：2026-10-19。起点：FIX2 冻结源（`BASE-FIX2-MANIFEST.sha256`；`g2_sender.rs` `18578926…0ca6`、`g2_live_shadow.rs` `6993893f…6ccc`、`g2_stage_a_runtime.rs` `d3bf2ad8…fdc4`）。

范围与约束（已遵守）：
- 只改了 `worktree/rh_preexec/` 下 3 个文件：`src/g2_sender.rs`、`src/bin/g2_live_shadow.rs`、`src/g2_stage_a_runtime.rs`（stage-A 只改了 R3-3 的两个方法 + 新增 1 个常量，其余一字未动）。`Cargo.toml` / `Cargo.lock` 未动（sha 与 BASE 清单相同），`--locked --offline` 通过；`python/` 未动（只读复制到 amd-mi50 跑交叉测试）。
- 没连实盘机、节点机、官方 feed 或任何公网 RPC；amd-mi50 上只用新目录 `/data2/t1p-r3-fix3/`（旧目录只读复制）。影子 256 块回放与 R2-VERIFY-3 同口径：只经 HTTP 读 amd-mi50 本机 `127.0.0.1:8547`（没开 8548/9642）。端到端测试的 9642/8548/8547 全是 `127.0.0.1` 上我自己起的假监听器。没读任何真实钥文件，测试只用仓库合成钥 / 进程内随机钥 / 明确"不是钥"的占位文件。
- `"eth_sendRawTransaction"` 仍只在 `HttpSubmit::submit_once`（S:985）与它的单测（S:2391）两处（`g2_live.rs:527` 是原有的拒绝列表单测，allowlist 早已登记）；`tests/source_scan.rs` 2/2。
- 没放宽任何资金闸、费率上限、储备、白名单、nonce 闸；引擎决策不变（影子 256/256 逐块相同，见 `reports/R3-RUST-TEST.md` §4）。

行号缩写（均为改后行号）：`S:` = `src/g2_sender.rs`，`SH:` = `src/bin/g2_live_shadow.rs`，`SA:` = `src/g2_stage_a_runtime.rs`。

---

## 1. 逐项

### R3-1【必改】先完整校验 sender 配置，再碰网络 / bind / flock；新增 `--check-sender-config`

问题：FIX2 的 `main()` 先建工作目录、绑 UDS、起 health（8547）/ 9642 读线程，之后才在 nodestate 块里 `SenderConfig::load`。配置一错 = 先连一次官方 feed 再退出。

| 位置 | 做法 |
|---|---|
| S:434-440 `load` / `load_with_sha256` | 配置文件只读一次；返回配置 + 所解析字节的 sha256（`deny_unknown_fields` 照旧）。`load` 保留原签名。 |
| S:455-469 `local_checks(kind)` | 把 `Sender::new` 里所有"只读配置和本地文件"的启动检查抽成一个函数，原顺序不变：`policy()`（EIP-55、approved_pools sha256、venues、runtime sha、chain id、单笔上限、submit_url 协议）→ V3-only → `intents_dir` 绝对 / socket 路径 ≤107 → R3-5 路径检查 → 本二进制 sha256 → `python_files` 逐个重算 → code registry sha256 + R9.1 范围（43/9/3）。`Sender::new` 现在调用它（S:1155），行为与原来逐条相同。 |
| S:470-495 `precheck(readonly, verify_signer, config_sha256)` | 启动前的纯本地全检：`local_checks` + 扩展账本（与 `Sender::new` 同样的元数据 / 哈希链 / 重放检查；**两种模式都只读打开**）+ socket 目录（0700、本 uid；路径若已存在必须是本 uid 的 socket）；**仅 submit**：固定 intent 目录（0700、本 uid、没有残留 intent，`INTENTS_DIR_NOT_EMPTY` / `INTENTS_DIR_INVALID`）、钱包锁父目录 / 已存在的锁文件规则、三个停哨兵都不存在、签名钥**文件**：`verify_signer=false`（`--check-sender-config`）只 `lstat` 元数据（0600、本 uid、≤256 B），不打开；`verify_signer=true`（正常 submit 启动）做完整 `FileSigner::load`（读、sha256、推导地址），`Sender::new` 之后照旧再加载一次。**readonly 任何情况都不碰钥文件**。整个函数不写、不建、不 bind、不 flock、不连网。 |
| S:511-533 | `SenderPrecheck`（+`to_json`）与两个只做 `lstat` 的辅助函数 `private_dir_ok`、`signer_metadata_ok`。 |
| SH:247-257 `sender_precheck` | `load_with_sha256` → `required_weth` = 引擎 WETH → `contract` = `--executor` → `cfg.precheck(..)`。错误码改为 `CONFIG_REQUIRED_WETH_NOT_ENGINE_WETH:…`、`CONFIG_CONTRACT_NOT_EXECUTOR:…`、`EXECUTOR_ARG_INVALID:…`（原来是 `REFUSED: sender config required_weth must be …` / `REFUSED: --executor must equal …`，语义相同）。 |
| SH:1548-1551 | `main()`：`refuse_production_key` + `sender_flags` 之后**立刻**调用 `sender_precheck(&args, submit, verify_signer = submit)`，失败 → `REFUSED sender config: <码>`，exit 1。此时还没有建工作目录、没有任何 socket / flock / 线程。 |
| SH:1622-1624 | nodestate 块不再二次读配置：直接取上面已校验的同一份解析结果（`sender_pre.take()`）。需要网络或 bind 的步骤（`RpcNode`、`HttpSubmit::new` + R7 `preflight`、`Sender::new` 里的 socket 锁 / `bind_fixed` / 钱包锁 / 探针文件）位置不变。 |
| SH:225 | 新 CLI 旗标 `--check-sender-config`。 |
| SH:1543 | `main()` 第一行之后：`--check-sender-config` 直接走 `check_sender_config_main` 并 `exit`（在 `refuse_production_key` 之前分流，函数内部同样先跑 `refuse_production_key`）。 |
| SH:259-277 `check_sender_config_main` / `check_sender_config_line` | 需要 `--mode sender --sender-config <path>` + 恰好一个 `--sender-readonly` / `--sender-submit`（其余 clap 必填参数要给但不校验）。stdout **一行 JSON**：成功 `{"sender_config_check":"OK","config_path",…,"readonly","submit","config_sha256","binary_sha256","candidate_digest","owner","contract","approved_pools","ledger_tail_sha256","ledger_tail_seq","ledger_next_nonce_hint","ledger_pending","ledger_blocked","signer_file"}`，exit 0；失败 `{"sender_config_check":"FAIL","error":"<码>",…}`，exit 3。CLI 用错：`CLI_REFUSED: …` / `CHECK_SENDER_CONFIG_REQUIRES_MODE_SENDER`，同样 exit 3。 |

新增单测：
- `g2_sender::tests::r3_1_precheck_runs_the_local_start_checks_and_touches_nothing`（S:2980）：readonly 钥文件不存在也通过（`untouched_readonly`）；submit 检查模式下钥文件是"不是钥"的垃圾 → 仍通过（`metadata_only`，证明没读），同一配置 `verify_signer=true` → `SIGNER_FILE_SHA_MISMATCH`；真合成钥 → `verified`。每次前后整棵目录（路径、大小、mode、mtime）完全相同，socket、socket 锁、钱包锁都不存在；通过的配置 `Sender::new` 也能启动。
- `g2_sender::tests::r3_1_precheck_refuses_what_the_start_refuses_and_touches_nothing`（S:3008）：20 种坏配置（pools sha、owner 非 EIP-55、V2、submit_url、python 文件改动、registry sha、账本缺失 / 0644、socket 目录 0755、socket 路径是普通文件、intents 相对路径、`..`、相对路径、钥 0644 / 缺失、intent 目录有垃圾 / 0755、钱包锁目录 0755 / 锁文件 0644、停哨兵存在）：precheck 各自给出对应码、目录树不变，**且 `Sender::new` 对同一配置也拒启**（precheck 没有新增任何拒绝，只是提前）。另 4 种只对 submit 生效的条件，readonly 的 precheck 和启动都照常通过。
- `g2_sender::tests::r3_1_config_is_read_once_with_its_sha256_and_unknown_fields_are_refused`（S:3056）：sha256 = 文件字节的 sha256；多字段 / 缺字段 → `sender_config_parse:`；文件不存在 → `sender_config_read:`。
- `r3_check_sender_config_tests::r3_1_check_sender_config_ok_and_fail_touch_nothing`（SH:1918，bin 内）：完整合成配置（43 池 / 9 资产 / 3 实现 / 合成 genesis / 占位钥文件）readonly、submit 都 exit 0，JSON 字段正确；9 种坏配置 + 4 种 CLI 用错都 exit 3 并给出码；全程目录树不变，`--work-dir` / `--ledger-dir` / socket / 锁文件都没被创建。设 `R3_CHECK_FIXTURE_OUT=<新目录>` 时额外留下一份夹具供手工 strace。

实机证据（`reports/R3-RUST-TEST.md` §6）：strace 下 `--check-sender-config` OK / FAIL 共 4 次，网络类系统调用 0、flock 0、写打开 0、改文件系统 0、钥文件 open 0；FIX2 vs FIX3 同一个坏配置端到端：FIX2 先连了 2 次（本机假监听器）、flock 10 次、建了工作目录才拒；FIX3 socket()/connect/bind/flock/mkdir 全 0，工作目录不存在。

### R3-2（NIT-1）readonly 探针文件 `create_new(true)`

| 位置 | 做法 |
|---|---|
| S:80 | 常量 `RO_PROBE_FILE_NAME = "readonly-tail-probe.bin"`。 |
| S:1103-1106 `RoProbe::open` | `create(true)` + `set_len(0)` → `create_new(true)`（O_CREAT\|O_EXCL，仍带 O_NOFOLLOW、0600）。路径上已有任何文件 → `RO_PROBE_FILE:…` 拒启，原文件一个字节都不动。（运行中超过 1 MiB 时清空的是本进程自己新建的那个文件，逻辑未改。） |

单测：`g2_sender::tests::r3_2_readonly_probe_file_is_created_new_and_never_truncated`（S:3073）：预先放一个内容为 `keep me\n` 的文件 → readonly 启动报 `RO_PROBE_FILE:`，文件内容不变；新目录 → 新建、长度 0、0600。

### R3-3（NIT-2）`readonly_rewind_admission` / `rewind_for_readonly` 限 readonly

| 位置 | 做法 |
|---|---|
| SA:270-272 | 新常量 `ADMISSION_REWIND_NOT_READONLY`。 |
| SA:279-284 `AdmissionGate::rewind_for_readonly(nonce, caller_readonly)` | 改为 `pub(crate)`；`caller_readonly == false` → `Err(ADMISSION_REWIND_NOT_READONLY)`，nonce 不动（返回错误，不 panic）。 |
| SA:326-328 `StageAWorker::readonly_rewind_admission(nonce, caller_readonly)` | 改为 `pub(crate)`，同上，透传结果。 |
| S:1535 | 唯一调用处传 `self.kind == ModeKind::Readonly`，错误向上返回（该分支本身只在 readonly 下可达）。 |

单测：`g2_sender::tests::r3_3_admission_rewind_is_refused_outside_readonly`（S:3087）：submit 发送端的 worker 调用 → `Err(ADMISSION_REWIND_NOT_READONLY)`；随后下一笔候选仍按 N0 被接纳并提交（证明 nonce 没被动过）；`AdmissionGate` 本身：非 readonly 拒、readonly 放行。原有 readonly 连续 would-sign 测试（`x3_*`、`z7_*`）照常通过。

### R3-4（NIT-3）`wallet_lock_path` 文档注释

S:411-413：改为"`--sender-submit` 启动即在 stage-A worker 里持锁直到进程退出（锁空闲 ⇔ 没有 submit 发送端在跑）；`--sender-readonly` 从不取、也不创建它（用运行目录私有锁）"，与 Z2 一致。仅注释。

### R3-5（NIT-4）所有路径字段拒绝 `..`（与 Python 同口径）

Python 参照：`python/g2_common.py` `load_python_config`（GC:376-380）：`not value or not Path(value).is_absolute() or ".." in Path(value).parts` → `PYTHON_CONFIG_PATH_INVALID`。

| 位置 | 做法 |
|---|---|
| S:444-454 `SenderConfig::check_paths` | 逐个检查 `signer_path`、`extension_ledger_path`、`wallet_lock_path`、`code_registry_path`、`python_root`、`intents_dir`、`budget_sock_path`、`stop_paths[0..2]`：含 `Component::ParentDir` → `CONFIG_PATH_PARENT_COMPONENT:<字段>`；空或非绝对 → `CONFIG_PATH_NOT_ABSOLUTE:<字段>`。`.` 两边都会被折叠（`Path::components` / `PurePath.parts`），`..b`、`b..`、`...` 这类普通名字两边都放行。字段名用 `stringify!(字段标识符)` 生成（= 配置 JSON 键名）——`tests/source_scan.rs` 禁止任何以 `"wallet_` 开头的字符串字面量，没有改 allowlist。 |
| S:463 | 在 `local_checks` 里、原有的 `intents_dir` / socket 路径专用检查之后调用（原有错误码不变），所以 `Sender::new`（三种模式）和 R3-1 precheck 都生效。 |

说明：除 `..` 外，同口径还把"空 / 相对路径"一并拒绝（Python 同一条规则就是这三项）。原来只有 `intents_dir`、`budget_sock_path` 要求绝对路径；核过 FIX2 冻结包 `g32r-20261018T184245Z/config/sender-config.readonly.json`，全部路径都是绝对路径且不含 `..`，不受影响。

单测：`g2_sender::tests::r3_5_every_config_path_refuses_a_parent_component_like_python`（S:3097）：10 个字段 × 6 个坏值（`/a/../b`、`/a/b/..`、`/..`、`../b`、`a/b`、空）→ 精确错误码；5 个好值（`/a/./b`、`/a/..b`、`/a/b..`、`/a/.../b`、`/a//b/`）通过；readonly、submit 启动时 `signer_path` / `stop_paths[2]` / `intents_dir` 带 `..` 都拒启。

### R3-6（需关注-2/-3）只加观测 + 空闲让路保底

**(a) 探针与账本是否同一文件系统**

| 位置 | 做法 |
|---|---|
| S:1240-1243 | `Sender::probe_fs_dev()`（readonly 探针文件的 st_dev，非 readonly 为 None）、`Sender::ledger_fs_dev()`（扩展账本打开时记下的 st_dev）。 |
| SH:1636-1639 | `sender_started` 日志新增 `probe_path`、`probe_fs_dev`、`ledger_fs_dev`、`probe_same_fs`（st_dev 相等；submit 下为 null），另加 `config_sha256`。 |

单测：`g2_sender::tests::r3_6a_probe_and_ledger_filesystem_ids`（S:3119）：两个值等于测试里自己 `stat` 的 st_dev；submit 下探针为 None。端到端（amd-mi50，本机假端点）实际输出：`"probe_fs_dev":66304,"ledger_fs_dev":66304,"probe_same_fs":true`。

**(b) 空闲让路计数 + 保底**

| 位置 | 做法 |
|---|---|
| S:81-84 | `IDLE_FORCE_AFTER_YIELDS = 32`、`IDLE_FORCE_AFTER = 100 ms`。 |
| S:1093-1098 | 新字段：`max_consecutive_idle_yields`、`max_idle_yield_span_ns`、`idle_forced_rounds`（公开计数），`consecutive_idle_yields`、`yield_streak_start`、`last_ctl_service`（内部）。`idle_yields` 沿用（累计）。 |
| S:1210-1225 `idle_tick_yielding` | 本轮开始时判断是否到保底：连续让路 ≥32 次，或距上次轮询 socket ≥100 ms。没到 → 与 Z5 完全相同（有新头就让路）；到了且确有新头待处理 → 这一轮照常跑完（先排队的 settle / stop，再**至多 1 个**连接），计 `idle_forced_rounds`。跑完一轮就把连续让路清零，并把"第一次让路 → 这一轮"的时长计入 `max_idle_yield_span_ns`。新头仍由调用方暂存、下一圈先处理，不丢不乱序。 |
| S:1226-1234 `idle_yield` | 让路一次：累计、连续、最长连续、最长跨度。 |
| S:1278 `poll` 末尾 | 每次轮询 socket（空闲轮或 `send()` 内的热路径）都刷新 `last_ctl_service`（保底的时钟起点）。 |
| S:1235-1239 `idle_stats_json` | 上述计数 + 两个阈值。 |
| SH:474 | 每条 nodestate 事件行（仅 sender 模式）加 `sender_idle`。 |
| SH:290、SH:442 | `Shared.sender_idle`：每个空闲轮后由 nodestate 线程更新快照。 |
| SH:1531、SH:1702 | 每小时 `rollup.jsonl` 行与退出时 `summary.json` 加 `sender_idle`（仅 sender 模式）。 |
| SH:447-448 | nodestate 线程退出时打一行 `{"sender_idle_final":…}` 到 stderr，并写入快照（循环一轮都没跑时 summary 也有值）。 |

影子模式（无 sender）以上字段都不出现，循环行为与原来逐字相同（256 块等价已复核）。

单测：`g2_sender::tests::r3_6b_idle_yield_floor_serves_a_stop_under_a_head_backlog`（S:3129）：`head_pending` 永远为真（永久积压）时，经 socket 发来的 stop 在第 33 轮（=32 次让路后）被处理（halt + 账本 `stop` 行），`idle_forced_rounds=1`、`max_consecutive_idle_yields=32`；时间保底：让路 1 次后等 105 ms，下一轮即使有头待处理也处理 stop，`max_idle_yield_span_ns ≥ 100 ms`；租约在积压下同样在保底内装上；无积压时不计强制轮。原 `z5_idle_round_takes_one_connection_and_yields_to_a_pending_head` 不改仍通过。

### R3-7（一级追加；只加诊断，不改任何判定）`SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` 的子因与预检头

背景：实盘 readonly 19:00:30Z 块 92001124 一个白名单候选（估净利 1.27e15 wei）被此码拒，原来三个子条件合在一个码里，分不清是哪一个。

| 位置 | 做法 |
|---|---|
| S:836-837 `NodeOut` | 新字段 `batch_b_same_head`、`batch_c_same_head`（`batches_same_head` 保留，恒等于两者之与）与 `preflight_heads`（JSON）。 |
| S:849-853 `head_view` | 一个 latest 头在报告里的形态：`number`（u64）、`hash10`（哈希字符串前 10 个字符 = `0x`+8 hex）、`base_fee`（十进制字符串）；解析不了的为 null。 |
| S:854-863 `head_change_detail` | 按固定顺序列出成立的子条件，用 `+` 连接：`BASE_FEE_MISMATCH`（A 首读 baseFee ≠ 候选 `c.base_fee`）、`FINAL_HEAD_MOVED`（A 末读 ≠ A 首读：number / hash / baseFee）、`BATCH_B_HEAD_DIFFERS`、`BATCH_C_HEAD_DIFFERS`（B / C 末读的 number+hash ≠ A 首读）。另有兜底 `BATCHES_HEAD_DIFFERS`，只在某个 NodeView 只给合并位时才会出现。 |
| S:913-916 `RpcNode::check` | 原式 `pinned OR (same(B) AND same(C))` 拆成 `(pinned OR same(B), pinned OR same(C))`，再 `batches_same_head = b AND c`，逻辑恒等；另记录 A 首读 / A 末读 / B 末读 / C 末读四个头 + `pinned`。 |
| S:1017-1020 `Timing` | 两个只用于诊断的字段 `reject_detail`、`preflight_heads`。 |
| S:1485-1487 | 节点批次一返回，就记下 `preflight_heads`（四个头 + `candidate: {block, hash10, base_fee}`）。此后不管被接受，还是被后面任何一道闸拒，报告里都有这一项。 |
| S:1493 | 判定表达式**一字未改**（仍是 `latest_base_fee != c.base_fee OR !final_head_same OR !batches_same_head`），返回的错误串仍是 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT`；只是返回前把 `head_change_detail(..)` 写进 `tm.reject_detail`。 |
| S:1435 `send` 报告 | `reject`（码）不变；`reject_detail`：本码时是子因串（如 `BASE_FEE_MISMATCH+BATCH_C_HEAD_DIFFERS`），其它拒绝仍是原来的完整错误串，接受时为 null；新增 `preflight_heads`（在节点批次之前就被拒时为 null）。影子二进制把整份报告放进事件行的 `sender` 字段，所以实盘 readonly 的事件行会直接带上这两项（仅 sender 模式）。 |
| S:1836、S:1848-1851（测试用 FakeNode） | 新增 `c_moves`（批次 C 的头不同；原来的 `other_batch_moves` 对应批次 B），并按同样形态合成 `preflight_heads`。 |

说明：`reject_detail` 用 `+` 连接的字符串而不用数组，是为了和其它拒绝的 `reject_detail`（字符串）保持同一类型；Python 侧没有任何代码读这个字段（已 grep `python/`、`staging-r3/`）。回放（`ReplayNode` → `RpcNode{pinned}`）下末读 / B / C 三个位仍恒为真，`preflight_heads.pinned=true`，四个头照实记录。

新增单测：
- `g2_sender::tests::r3_7_head_change_reject_detail_names_each_subcause`（S:3164）：FakeNode 下四种单一子因，加两种组合（`BASE_FEE_MISMATCH+BATCH_C_HEAD_DIFFERS`、四个同时成立）：错误串都恰为 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT`，报告的 `reject_detail` 精确等于子因串，`preflight_heads.candidate` 等于候选的 block / base_fee / hash10，四个头都有 number / hash10 / base_fee，C 头不同时 `c_last.hash10` 是移动后的值；全程账本无新行、无提交。其它拒绝（`CONTRACT_RUNTIME_SHA_MISMATCH`）的 `reject_detail` 仍是原错误串，且带 `preflight_heads`；接受时 `reject_detail=null`，`preflight_heads` 仍在；在节点批次之前就被拒（`NO_VALID_LEASE`）时 `preflight_heads=null`。
- `g2_sender::tests::r3_7_rpc_preflight_heads_from_raw_json`（S:3196）：走原始 JSON-RPC（生产 `RpcNode` 的解析）：分别改 A 末读 / B 末读 / C 末读时，三个位精确对应，`preflight_heads` 里只有被改的那个头的 `hash10` 变成 `0x66666666`，`reject_detail` 分别为 `FINAL_HEAD_MOVED` / `BATCH_B_HEAD_DIFFERS` / `BATCH_C_HEAD_DIFFERS`；节点 baseFee 与候选不同时只有 `BASE_FEE_MISMATCH`，`a_first.base_fee` 与 `candidate.base_fee` 都如实；恢复后正常签名并提交。
- 原有 `x6_rpc_check_raw_json_three_batches_must_see_one_head` 等对这个码的断言一律没改，照样通过。

---

## 2. 变异实测（amd-mi50 `/data2/t1p-r3-fix3/mut4/`，独立源码 + target，最终源码）

方法同 FIX2：`tools/mutate3.py` 对每个变异要求原文恰好出现一次 → 替换 → 只跑对应单测（`--exact`）→ 逐字节恢复；结束时三份源文件 sha256 与开始时相同（`restored=True`）。结果原文：`mut4/mutations-fix3.json`、`mut4/mutations-fix3.log`（副本在 `logs-r3/amd-mi50/`）。

| 编号 | 改掉的东西 | 对应单测 | 结果 |
|---|---|---|---|
| R3-6b-a | 保底整体关掉（`due=false`） | `r3_6b_*` | 变红 |
| R3-6b-b | 只去掉"连续 32 次"条件 | `r3_6b_*` | 变红 |
| R3-6b-c | 只去掉"100 ms"条件 | `r3_6b_*` | 变红 |
| R3-2 | 探针恢复 `create(true)` | `r3_2_*` | 变红 |
| R3-3 | 去掉非 readonly 拒绝 | `r3_3_*` | 变红 |
| R3-5 | 去掉 `..` 检查 | `r3_5_*` | 变红 |
| R3-1-stop | precheck 去掉停哨兵检查 | `r3_1_precheck_refuses_*` | 变红 |
| R3-1-sockdir | precheck 去掉 socket 目录检查 | `r3_1_precheck_refuses_*` | 变红 |
| R3-1-intents | precheck 吞掉 intent 目录错误 | `r3_1_precheck_refuses_*` | 变红 |
| R3-1-signer-verify | 正常 submit 启动不再验钥 | `r3_1_precheck_runs_*` | 变红 |
| R3-1-signer-meta | 检查模式不再查钥文件元数据 | `r3_1_precheck_refuses_*` | 变红 |
| R3-1-check-reads-key | `--check-sender-config` 改为读钥 | bin `r3_1_check_sender_config_*` | 变红 |
| R3-1-check-skips-precheck | 检查模式失败时退回宽松校验 | bin `r3_1_check_sender_config_*` | 变红 |
| R3-7-a | 子因里漏掉 `BATCH_C_HEAD_DIFFERS` | `r3_7_head_change_*` | 变红 |
| R3-7-b | 报告 `reject_detail` 不再用子因 | `r3_7_head_change_*` | 变红 |
| R3-7-c | B / C 两个位对调 | `r3_7_rpc_preflight_heads_*` | 变红 |
| R3-7-d-decision | **判定**改成只看 B（证明拆分后判定仍被原测试钉住） | 原有 `x6_rpc_check_raw_json_three_batches_must_see_one_head` | 变红 |
| R3-7-e-heads | `a_last` 记成首读 | `r3_7_rpc_preflight_heads_*` | 变红 |

18/18 全部变红。`main()` 里"先校验再连网"的顺序没法用单测变异，由端到端 A/B（FIX2 vs FIX3 二进制 + strace）证明，见测试报告 §6。

---

## 3. 改后 Rust 源文件 sha256（只列改动的 3 个；Mac W3 与 amd-mi50 一致；对 BASE 清单 262 个 worktree 文件逐一核对，只有这 3 个不同，无新增 / 缺失）

```
357f05844389d8ae278eb698ff74f3512af234c9bd350dc339826d81884990ec  worktree/rh_preexec/src/g2_sender.rs
143b958aa96af35333199e0c86115a089fadb2a4616bd752ccad961e9964887d  worktree/rh_preexec/src/g2_stage_a_runtime.rs
aba33fb859e23533758f0baa47b3255feba96ad3ae5312b88659da72e6019bcb  worktree/rh_preexec/src/bin/g2_live_shadow.rs
```
未变：`Cargo.toml` `352dace0…2bdf`、`Cargo.lock` `8ae6f7c6…5140`（与 BASE 清单相同）。

aarch64 冻结件：`staging-r3/frozen/g2-live-shadow`，sha256 **`5e7d57152d6acf0265077a749ef7f69f84a97fdd466a1c5b7fc59ead95c46973`**，**7,944,808 字节**，`ELF 64-bit LSB executable, ARM aarch64, statically linked, stripped`；两个空目录各重编一次，逐字节相同（`cmp` 无差异），证据见 `reports/R3-RUST-TEST.md` §7。

---

## 4. 未决 / 需一级知悉

1. **flock / socket 争用仍在连网之后才暴露**（按"bind/flock 步骤保持原位"）：另一个 sender 正持有 `<budget_sock_path>.lock`（`BUDGET_SOCK_LOCK_UNAVAILABLE`）、socket 上有活监听者（`BUDGET_SOCK_IN_USE`）、Python 直写正持钱包锁（submit：`WALLET_LOCK_OR_STAGE_A_UNAVAILABLE`）——这三种是运行状态而不是配置，判断它们必须取 flock 或 connect UDS，所以仍在 9642/8548 读线程启动之后。换装 / GO 前的操作手册应先确认旧进程已退、Python 没在直写；如需在连网前也挡住，可以加"非阻塞试取 flock 后立即释放"的预检，但那就等于提前取锁，需要一级裁定。
2. **钥文件内容错误在检查模式下看不出来**：`--check-sender-config` 按要求不读钥，只查元数据，所以 sha256 不符 / 推导地址不符只能在正常 submit 启动时发现——不过正常 submit 启动现在在连网前就做完整验钥（`verify_signer=true`），仍不会烧连接。readonly 永远不读钥。
3. **检查模式不校验其余 CLI 参数**：`--node-ws-url` / `--fullexec=0` / `--max-block-slack 1` / universe 等不在 `--check-sender-config` 里检查（它们在真实启动中本来就在连网之前检查）。clap 的必填参数（`--work-dir --allowed-root --ledger-dir --v2-fees --universe`）仍要写上，但不会被创建或读取。
4. **报错文本变化**：`required_weth` / `contract≠--executor` 两条拒启信息改为带码的 `REFUSED sender config: CONFIG_REQUIRED_WETH_NOT_ENGINE_WETH: …` / `CONFIG_CONTRACT_NOT_EXECUTOR: …`；新增码 `CONFIG_PATH_PARENT_COMPONENT:<字段>`、`CONFIG_PATH_NOT_ABSOLUTE:<字段>`、`CONFIG_BUDGET_SOCK_DIR_INVALID`、`CONFIG_BUDGET_SOCK_PATH_OCCUPIED`、`CONFIG_WALLET_LOCK_DIR_INVALID`、`CONFIG_WALLET_LOCK_FILE_INVALID`、`STOP_SENTINEL_PRESENT_OR_INVALID:<原因>`、`SIGNER_FILE_MISSING`、`ADMISSION_REWIND_NOT_READONLY`、`CHECK_SENDER_CONFIG_REQUIRES_MODE_SENDER`、`CLI_REFUSED:`。如有脚本 grep 旧文本需同步（我在 staging 包里没找到依赖旧文本的地方，未逐一核 `cutover.sh` / `freeze.sh` 的新版，它们正由打包执行器修改）。
5. **R3-6b 保底的代价**：持续积压时，强制轮大约每 100 ms 跑一次；没有待处理连接 / settle 时只是一次非阻塞 accept（微秒级）。若恰好有一个到期的排队 settle，会做 R10 回执读取（本机节点约毫秒级，最坏受 RpcClient 3 s 超时限制，与 Z5 未决 4 相同，开始后不打断）。连续让路计数只由空闲轮清零；热路径 `send()` 内的轮询只刷新 100 ms 时钟，所以排队的 settle 最迟在 33 个空闲轮内被处理。
6. **R3-6a 只在 readonly 有意义**：submit 没有探针文件（`probe_fs_dev=null`、`probe_same_fs=null`）。实盘机上的同盘结论要看换装后 `sender_started` 那一行。
7. **残留文件**：W3 下 `target-aarch64-superseded-r3pre/`、`target-aarch64-superseded-r3pre2/`（各约 0.8 GB，是 R3-6 收尾小改、R3-7 之前的重编目录，已被取代，可删）、`logs-r3/superseded-74e19d9f/`（R3-7 之前那版二进制 `74e19d9f…` 及其日志）与 `tmp-aarch64/`；amd-mi50 `/data2/t1p-r3-fix3/` 下的测试目录（`mut/`、`mut2/`、`mut3/`（一次启动顺序出错、已中止的副本）、`mut4/`、`e2e/`、`tmp-t249/`、`out/`）。我没有删除任何东西，留给一级处理。另需如实说明：本轮早期的 amd-mi50 脚本里有几处 `rm -rf`，对象全是**本轮自建**的测试子目录（`/data2/t1p-r3-fix3/` 下的 `e2e`、`mut`（这两处是首次创建前的空操作）、`tmp-t249/full`、`tmp-t249/final`、`tmp-t249/rep`、`e2e/root-*`，以及 `rm -f` 一个测试生成的 `ext-ledger-roundtrip.jsonl`），都用 `$R=/data2/t1p-r3-fix3` 拼出的绝对路径，没碰任何其它目录。后来按全局约定改成了只新建不删除（最终那一轮验证用的就是新脚本）。

---

## 5. R3-8（一级追加，必改）nodestate 候选改用头 N 自己的 baseFeePerGas

FIX3 已 ACCEPT（`staging-r3/frozen/g2-live-shadow` `5e7d5715…` 未动）。本节在 FIX3 之上改。测试证据见 `reports/R3-8-RUST-TEST.md`，日志在 `logs-r3-8/`，amd-mi50 目录 `/data2/t1p-r3-8/`（新建，只新建不删除）。

**根因（一级已用实盘数据证实）**：`ns_decide` 的 `basefee` 取的是 `sh.basefee`，而它只由 `health_main` 每 500 ms 轮询 latest 时写入，属于"上次轮询时的那个块"，不是头 N 自己的 baseFee（实盘 2260 条里 2246 条不同，例如块 92001124：头 20088000、引擎 20000000）。这个值一路传到 `CandidateIn.base_fee`，而 sender 预检要求 `节点 latest baseFee == c.base_fee`，所以几乎每个候选都被 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT`（`BASE_FEE_MISMATCH`）拒。

| 位置 | 做法 |
|---|---|
| SH:526-532 `ns_head_basefee(head_basefee, polled, sender_mode)` | 新函数：头里有 baseFeePerGas → 用它，来源 `head`；没有 → sender 模式 `Err("head_basefee_missing")`（**不回退**到轮询值），影子模式回退轮询值，来源 `health_poll`（原行为）；取到 0 → `basefee_unknown`（与原来相同）。 |
| SH:547-550 `ns_decide` | 原 `let basefee = c.sh.basefee.load(..); if basefee == 0 { unk("basefee_unknown") }` 改为调用上面的函数（sender 模式 = `c.signer.sender.is_some()`），失败 → `NODESTATE_UNKNOWN` + 原因；事件行加 `basefee_source`（`head` / `health_poll`）。之后 `PipeIn.basefee`（gas_cost / 净利 / minProfit）、REVM 模拟 gas price、`signer.shadow(.., basefee, ..)` → `send_path` → `CandidateIn.base_fee`（以及 `prepared_max_fee = 3×base_fee`）全部沿用这个变量，代码没动。 |
| SH:1430-1431 | 全执行（feed）路径 `process_msg_inner` 只加注释：它仍用轮询值，但 sender 模式要求 `--fullexec=0`（不调用 `process_frame`），而且 sender 只挂在 nodestate 的 signer 上，到不了 sender。行为未改。 |
| S:1435 `send` 报告 | 新增 `candidate_base_fee`（十进制字符串，每份报告都有）。sender 的判定表达式未改。 |
| `src/bin/g2_live_shadow_t2/replay.rs` L129-135、L152、L195（`#[ignore]` 测试 harness，不进生产路径） | 两个仅测试用旋钮（不设 = 行为不变）：`T2_POLLED_BASEFEE_SKEW=<wei>`（"轮询值" = 头 + 偏移，复现实盘的偏差），`T2_DROP_HEAD_BASEFEE=1`（交给管线的头不带 baseFee，钉住的节点 latest 仍是真值）；`harness.json` 记录这两个值。 |

没有放宽任何闸；sender 判定表达式、`prepared_max_fee` 公式、费用 / 储备 / 白名单 / nonce 闸都没动。影子模式的决策只在"头的 baseFee ≠ 轮询值"时才会变（实盘就是这种情况），变化只经 gas_cost → 净利 / minProfit 传导（见测试报告 §3(b)：+88000 wei 偏移下 FIX3 有 37 块的金额变化、0 块 outcome 变化）。

新增单测：
- `r3_8_head_basefee_tests::r3_8_nodestate_candidate_basefee_is_the_heads_own`（SH:1971 起，bin）：头 20088000 / 轮询 20000000 → sender 与影子都得到 20088000、来源 `head`；没有轮询值时头也够用；头缺失：sender → `head_basefee_missing`，影子 → 轮询值、来源 `health_poll`；两者都为 0 / 头为 0 → `basefee_unknown`。
- `g2_sender::tests::r3_8_report_carries_candidate_base_fee`（S:3227）：无租约、被拒（候选 baseFee ≠ 节点 → 仍是 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` / `BASE_FEE_MISMATCH`）、接受，三种报告都带 `candidate_base_fee`，值等于交进来的 `c.base_fee`。

端到端证据（回放，见测试报告 §3）：
- FIX3 vs R3-8 不设旋钮：256/256 相同（回放里两种来源取值相同）。
- 加 +88000 偏移：FIX3 sender 的 3 个进了节点检查的候选全部 `BASE_FEE_MISMATCH`，R3-8 的 5/5 `candidate_base_fee` = 头，且都过了头检查。
- 头缺 baseFee：R3-8 sender 模式 252 个有效头全部 `head_basefee_missing`，0 次进 sender。

变异：`/data2/t1p-r3-8/mut-*`，21/21 全部变红（FIX3 的 18 个，加 `R3-8-a-fallback`、`R3-8-b-poll-first`、`R3-8-c-report`）。

**R3-8 改后源文件 sha256（相对 FIX3 改了 3 个）**：
```
21f25e8eba74f1745368a6a81190b52443fa082e387892dd7689541e2e3f799c  worktree/rh_preexec/src/g2_sender.rs
ab0043e13d7a2aad60b2f83df2e7b2476031cf55ad124f2cd54215cfafc2bbe6  worktree/rh_preexec/src/bin/g2_live_shadow.rs
de518de96dc6b82a23ef25d4d5f21c44db4335f68ebb636fcf9ed12c57c726b0  worktree/rh_preexec/src/bin/g2_live_shadow_t2/replay.rs
143b958aa96af35333199e0c86115a089fadb2a4616bd752ccad961e9964887d  worktree/rh_preexec/src/g2_stage_a_runtime.rs   (与 FIX3 相同)
```
相对 BASE（FIX2）清单共 4 个文件不同；`Cargo.toml` / `Cargo.lock` 未变。

**aarch64**：`staging-r3/frozen-r3-8/g2-live-shadow`（新目录），sha256 / 字节数 / 两次空目录重编一致的证据见 `reports/R3-8-RUST-TEST.md` §5。

**R3-8 未决**：
1. 全执行（feed）路径仍用轮询 baseFee（只加了注释）。它只影响 `--fullexec=1` 的影子统计，不影响 sender；要统一的话，需要从 feed 帧里取该块 header 的 baseFee，属于另一处改动。
2. 影子模式缺头 baseFee 时按要求保留回退；那时 `basefee_source=health_poll`，统计里可以看到。实盘 newHeads 一向带 baseFeePerGas（`NHead.basefee` 是 Option，只有节点不给时才缺）。
3. 回放里看到一个原有的不稳定点（与本轮无关）：`src/g2_universe.rs` 的 `diagnose_quotes`（只在"没有候选"时跑）用 3 ms 墙钟截止重新枚举环，机器忙时会把原因标签从 `state_range_incomplete` 变成 `no_cycle_through_touched_pools`。outcome 不变，但 strict 比对会把它算成"决策差异"。详见 `reports/R3-8-RUST-TEST.md` §3(e)。建议另立项改成按环数截止。
4. 第 1 轮验证后，我把被新函数挤开的 `ns_decide` 文档注释挪回了原位（只改注释，二进制逐字节不变），然后用最终源码把全部验证重跑了一遍。
5. 实盘 readonly 改用头 baseFee 后，`BASE_FEE_MISMATCH` 应该基本消失；`FINAL_HEAD_MOVED` / `BATCH_*_HEAD_DIFFERS` 仍可能出现，因为预检期间头确实会动（约 0.11 s 一块），这是另一类原因，可用 R3-7 的 `reject_detail` 观察。

---

## 6. R3-9（一级追加，必改，独审 #5 R38-SF-1）sender 模式保留"健康线程至少成功轮询过一次"的存活闸

R3-8 已 ACCEPT（`staging-r3/frozen-r3-8/` 的 `f735f890…` 和 `staging-r3/frozen/` 的 `5e7d5715…` 都没动）。证据见 `reports/R3-9-RUST-TEST.md`，日志在 `logs-r3-9/`，amd-mi50 用新目录 `/data2/t1p-r3-9/`（只新建，没有删除）。

**问题**：FIX3 的 `if sh.basefee == 0 { basefee_unknown }` 其实隐含了一道启动闸：`sh.basefee` 只有在 `health_main` 第一次成功轮询后才非 0。而 `node_paused`（节点落后 / 同步中）默认是 false，也只有 `health_main` 会改它。R3-8 在 sender 模式下完全不看轮询值，于是在第一次健康轮询完成之前（这次 RPC 最长 5 s），"节点落后"这道闸实际没有生效。

| 位置 | 做法 |
|---|---|
| SH:528-531 `ns_head_basefee` | 函数开头加一行：`if sender_mode && polled == 0 { return Err("health_not_yet_polled") }`，返回 `NODESTATE_UNKNOWN`。只用"轮询过没有"这个事实，不用轮询到的值；sender 拿到的 baseFee 仍只来自头 N。影子模式不受影响（仍是 R3-8 行为）。检查放在函数内的第一步，所以 sender 模式下它先于 `head_basefee_missing` 判定，两者都是 fail-closed。 |
| SH:1982-1985（单测 `r3_8_nodestate_candidate_basefee_is_the_heads_own`） | 原来那条"还没轮询过也照常出候选"的断言改为期望 `health_not_yet_polled`；另加两条：sender 下头缺 baseFee 且未轮询过 → `health_not_yet_polled`；影子下未轮询过、头有值 → 仍用头值（影子行为不变）。 |

没有其它改动，判定表达式和各道闸都没动。

变异：新增 `R3-9-health-gate`（删掉这一行），被上面的单测杀掉；全套 22/22 变红（`/data2/t1p-r3-9/mut-222644/`，`restored=True`）。

**R3-9 改后源文件 sha256**（相对 R3-8 只改了 1 个文件）：
```
4c63b3ccbd80ff9a8d8f0d08bf740e25033cc7cd12de7285685ef75c38b2e0f8  worktree/rh_preexec/src/bin/g2_live_shadow.rs
21f25e8eba74f1745368a6a81190b52443fa082e387892dd7689541e2e3f799c  worktree/rh_preexec/src/g2_sender.rs              (同 R3-8)
de518de96dc6b82a23ef25d4d5f21c44db4335f68ebb636fcf9ed12c57c726b0  worktree/rh_preexec/src/bin/g2_live_shadow_t2/replay.rs (同 R3-8)
143b958aa96af35333199e0c86115a089fadb2a4616bd752ccad961e9964887d  worktree/rh_preexec/src/g2_stage_a_runtime.rs     (同 FIX3)
```

**aarch64**：`staging-r3/frozen-r3-9/g2-live-shadow`（新目录），sha256 **`d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4`**，**7,945,064 字节**，静态链接、已 strip。在两个新空目录（`W3/target-aarch64-r3-9`、scratchpad `target-aarch64-r3-9-clean`）各编一次，逐字节相同。

**R3-9 未决 / 说明**：
1. sender 进程启动后，到第一次健康轮询成功前（正常不到 1 s，RPC 超时上限 5 s）收到的头，都会记成 `NODESTATE_UNKNOWN` / `health_not_yet_polled`，不进 sender。这是有意的 fail-closed。
2. 只检查"轮询过一次"，不检查轮询是否新鲜（例如健康线程后来一直失败）。持续失败时 `node_paused` 由 `health_main` 自己的逻辑决定，与 FIX3 相同，本轮没改。
3. R3-8 未决里的其它条目不变。
