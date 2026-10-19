# R3-REVIEW-4：FIX3 小修轮 + staging-r3 打包/换装工具 独立评审（独审 #4，非作者）

日期：2026-10-19（本机 UTC 2026-10-18T20:3xZ）。只读审查：没有 ssh/scp，没有连接任何机器或网络端点，没有读任何钥文件，没有修改 W / W3 下除本报告以外的任何文件，没有执行 `rm -rf`。所有复跑、变异实验都在会话 scratchpad 的新目录里完成。

- W3 = `wt-liq-t1p-sender-r3-20261019`（被审）
- W = `wt-liq-t1o-sender-r2-20261018`（FIX2 冻结版，独审 #3 已过）
- 行号缩写：`S:` = W3 `worktree/rh_preexec/src/g2_sender.rs`，`SA:` = `src/g2_stage_a_runtime.rs`，`SH:` = `src/bin/g2_live_shadow.rs`，`CO:` = `staging-r3/cutover.sh`，`FZ:` = `staging-r3/freeze.sh`，`GC3:` = `staging-r3/tools/g32_configs.py`，`MON:` = `staging-r3/pkg-template/materials/monitor_live_r3.py`

---

## 0. 总裁定：**ACCEPT_WITH_FINDINGS**

| 级别 | 数量 | 编号 |
|---|---|---|
| BLOCKER | 0 | — |
| SHOULD-FIX | 2 | SF-1（freeze 源码清单没覆盖真正参与编译的兄弟 crate）、SF-2（live GO 不把 live-r3 监护是否起来、是否读到上限当作起签发器的前提） |
| 需关注 | 5 | A-1 … A-5 |
| NIT | 7 | N-1 … N-7 |

放行建议：
- **S1（g32r → g32s，readonly）可以推进。** SF-1 现在有一个临时办法：freeze 之前跑一次 `shasum -a 256 -c BASE-FIX2-MANIFEST.sha256`，确认只有预期的 5 个文件不同。我本轮已经跑过：315 OK / 6 FAILED，其中 5 个是本轮预期改动的文件，第 6 个是 `.pytest_cache`。这说明兄弟 crate 与 FIX2 冻结时完全相同，所以现在这个二进制不受 SF-1 影响。
- **S2（g32s → g32L，live）的 freeze 和 GO 之前，要先修好 SF-1 和 SF-2。** 如果不修，需要一级明确书面豁免。两项都只涉及几行脚本。

Rust 增量中的资金不变量没有被削弱：readonly 隔离、nonce 闸、预留、上限、白名单、"submit 只一次"都与 FIX2 相同。R3-7 只增加了诊断信息。Python 重试不会把"已经上链但读失败"误判成可以释放预留。

---

## 1. 逐条结论（任务清单 1–8）

| # | 审查项 | 结论 | 证据（文件:行） |
|---|---|---|---|
| 1 | readonly 在任何路径上都不读钥、不签名、不写生产扩展账本、不取生产钱包锁、不广播；readonly 包内没有 submit 路径 | **PASS** | 预检中 readonly 不碰钥文件，报 `signer_file="untouched_readonly"`（S:477-480）。`Sender::new` 在 readonly 下 signer 为 None，账本用 `open_readonly` 打开，用的是运行目录里的私有锁 `readonly-admission.lock`（S:1157-1166）。`ExtLedger::append` 在不可写时拒绝 `LEDGER_READONLY`（S:268）。settle 被 `SENDER_READONLY_NO_LEDGER_WRITES` 拒绝（S:1299）。readonly 分支在预留之前就停（S:1531-1535）。探针用 `create_new`，只建在本次运行的私有目录里（S:1104-1105）。配置生成：readonly 的账本和锁等于 `readonly_state`，并且断言不等于生产路径（GC3:182-190）。污染扫描覆盖启动脚本、conf、配置、监护和 readonly 的 cutover（GC3:339-392；freeze 在 FZ:256-265、296 跑两遍）。readonly cutover 不起 reconcile。说明：二进制和 `python/b2` 里本来就有 submit 代码（同一份冻结件，模式只由 argv 决定），readonly 的启动器到不了这些代码 |
| 2 | R3-1：sender 模式下所有 TCP/UDS/flock/mkdir/线程都在 `precheck` 成功之后；`--check-sender-config` 零 socket、零写、readonly 不读钥、submit 只做 lstat | **PASS**（附 A-2） | `main()` 的顺序：`Args::parse` → `--check-sender-config` 分流（SH:1543）→ `refuse_production_key` → `sender_flags` → `sender_precheck`（SH:1548-1551）→ 之后才是 mkdir（SH:1582）、health 线程（SH:1603）和 9642 reader（SH:1616）。`precheck` 只做读和 lstat：`local_checks` 读配置、python 文件、registry、`/proc/self/exe`（S:456-470）；账本只读打开；`private_dir_ok` 是 lstat（S:527）；`recover_intents` 只读；`StopMonitor::start` 只 lstat（SA:304）。submit 检查模式下钥文件只做 `symlink_metadata`（S:529-533）。正常 submit 启动走 `verify_signer=true`，在连网之前完整验钥。作者在 strace 下 4 次运行：网络调用 0、flock 0、写打开 0、钥文件 open 0（`logs-r3/amd-mi50/strace-check.log`）。FIX2 与 FIX3 在同一份坏配置下的端到端对比：FIX3 的 connect、bind、flock、mkdir 全是 0（`e2e-r3-1.log`）。剩余缺口见 A-2：运行状态类失败仍然发生在连 feed 之后 |
| 3 | R3-6 的保底会不会改变有候选时的热路径决策或时延，会不会让 stop/settle 饿死；R3-3、R3-5 有没有可绕过的路径 | **PASS**（附 A-1、A-3、N-5） | 强制轮只在 `ns_process_head` 返回之后才会发生，不会插到某个候选的处理过程中间（SH:421-441）。它可能改变的只是"控制面先处理"和"下一个待处理头"的先后：(a) stop 提前生效，更安全；(b) 租约提前装上，但所有闸照样检查；(c) settle 只有在 attempt=`submitted` 时才会排队，而这时 `send()` 本来就被 `SUBMIT_UNSETTLED_PREVIOUS_ATTEMPT`（S:1458）挡住，所以不会耽误可发的候选。保底不可能被关掉：连续让路 32 次，或距上次轮询 100 ms，二者满足其一就强制处理（S:1213-1225）。stop/settle 最多等 32 次让路或 100 ms 乘以排在它前面的连接数，**不会饿死**。R3-3 的方法改成 `pub(crate)`，二进制 crate 调不到；唯一的调用处传入 readonly（S:1535；SA:281、328）。R3-5 覆盖了配置里全部 10 个路径字段（S:444-454，与 `SenderConfig` 的 PathBuf 字段逐一对过）；`python_files` 的键原本就只允许 Normal 组件（S:540）。没有找到可绕过的路径 |
| 4 | R3-7 只加观测：判定表达式和错误串都不变 | **PASS**（附 N-1） | 判定表达式（S:1493）与 W 中的同一行逐字相同，返回的仍是 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT`。`batches_same_head` 写法改了，但真值表相同：`(p∨b)∧(p∨c) ≡ p∨(b∧c)`（S:914-915）。`reject_detail` 只有在这个错误码出现时才是子因字符串，其余情况与原来相同（S:1435）。作者的变异 R3-7-d（把判定改成只看 B）被原有的 `x6_*` 测试杀掉，说明判定由原测试钉住 |
| 5 | Python 重试：会不会把"已上链但读失败"判成可释放预留；上限是否与状态机一致；内容错是否确实不重试 | **PASS** | 重试只能把结局推向两种：一是 settled，前提是全部内容核对都通过（`verify_receipt`、nonce+1、余额差等于手续费，代码一字未改）；二是 unknown（CLOSEOUT_UNKNOWN）→ stop，预留不释放。测试 `test_fix3b_post_receipt_transport_errors_exhausted_same_outcome_as_before` 断言账本 `unknown`+`stop`、pending 仍在、halt。只有 b2 适配器的两个传输码会重试；200 但不是 JSON、JSON-RPC error 对象、绑定不符都不重试，b2 `arb_runtime_adapter.py:1123-1166` 把这几类分成不同的码。上限：等回执 1+3 次，与 Z12 共用一个计数；回执之后的读另有 3 次，两次读共用，间隔 2 s。Rust 端 settle 每 2 s 重读一次、没有上限（S:1354-1357），由 Python 决定 UNKNOWN，两边不冲突。我在副本里做了 5 个变异，全部被杀（见 §3） |
| 6 | cutover：停旧 → 等归零 → 起新；30 s 不归零就 ABORT；失败不自动重连；GO/ROLLBACK 需要 `PATROL_CRON_PAUSED=1`；不用 KILL/pkill/kill-server；不读 secrets；live 的各项闸；ROLLBACK 的去向 | **PASS**（附 SF-2、N-2、A-4） | 顺序：停签发器 → 确认没有对账器 → 停监护 → TERM 影子 → `wait_ports_zero`，30 s 不归零就 fail（CO:360-371、71）。起新之后不归零也不重试（CO:378-384，exit 21）。`PATROL_CRON_PAUSED`（CO:106-108）。渲染后的两份 cutover 用 grep 查过，没有 `kill -9`、`KILL`、`pkill`、`kill-server`、`secrets` 读取，也没有 `rm`。live 闸：授权文件存在、不是符号链接、sha 相等（CO:110-115），check 带 `--require-live-auth` 再核一次（GC3:562-583）；intents 为空（CO:319-321，GC3:535-540，启动脚本，Rust）；账本没有未终结 attempt、不是 stopped（GC3:478-526，preflight `--mode full`，CSC 的 `ledger_pending=false`/`ledger_blocked=null`）；生产账本 0600、nlink 1（GC3:417-425）；`/proc/locks` 按 主:次:inode 查持有者（CO:86-91、296-298）；先起对账器、最后起签发器，未确认就 exit 23/24，两者都不起（CO:444-461）。ROLLBACK：S1 回到 g32r，S2 回到 g32s；账本没终结时留着对账器，exit 22（CO:468-536）。与 r2 的 `t1o-cutover-g32r.sh` 逐段对照：r2 的检查全部保留。注意：cutover 还没有在 Linux 上跑过（A-4） |
| 7 | `monitor_live_r3.py`：相对 r2 只去掉"submit>0 即停"；新增的停止条件正确；其余规则逐字节相同；对账器缺失只告警 | **PASS**（附 SF-2 的 fail-open 部分、N-3、N-7） | `diff monitor_first10_r2.py monitor_live_r3.py` 只有这些块：r2 的三处 `>0` 停（parse_event、evaluate_sample 的 `submit_nonzero`、rollup）都已去掉；新增单事件 `>1`（MON:119-123）、本 run 累计 `> caps.max_submit_started`（MON:400-419、635）、生产账本出现 `stop`/`unknown`/`aborted`（MON:423-437）；对账器缺失只写 `ALERT:`（MON:440-452），不会进入可执行原因。r2 模板与盒上 g32r 实装的监护逐字节相同（替换 BASE 后 diff 为空）。16/16 单测通过，4 个变异全部被杀 |
| 8 | freeze.sh：源码清单闸、冻结前后不变闸、变体污染扫描、live 的四条强制（旧包 g32s、r2 摘要相等、必须选 live-monitor、CSC 能力） | **部分不合格 → SF-1** | 清单闸（FZ:142-145）和前后不变闸（FZ:273-274）**本身逻辑正确，但覆盖范围不对**，见 SF-1。污染扫描：PASS（FZ:264、296）。live 四条强制：PASS（FZ:83、84+194、85、159-166）。我用**真实 FIX3 二进制**跑了一遍 freeze：auto 模式得到 `CHECK_SCFG=1 (src=1 bin=1)`，两份 cutover 都渲染成 `CHECK_SCFG="1"`，live 的 FREEZE-RECORD 里 `check_sender_config: 1`（§3） |

---

## 2. 发现表

| ID | 级别 | 文件:行 | 问题 | 可复现的失败场景 | 建议 |
|---|---|---|---|---|---|
| **SF-1** | SHOULD-FIX | FZ:30-34 `src_manifest()`；`sandbox/run-sandbox.sh:28-30`（同一口径）；`worktree/rh_preexec/Cargo.toml:57-63`；`target-aarch64/aarch64-unknown-linux-musl/release/g2-live-shadow.d` | 源码清单只统计 `worktree/rh_preexec/**` 下的 `.rs` 和 `Cargo.*`。但 `g2-live-shadow` 实际编译的是兄弟路径依赖 `../rh_hotpath ../rust_fastpath ../rh_quote ../rh_core ../rh_discovery`，以及 `include_str!` 引入的 `worktree/config/{v2_fee_table,unsupported_v3_variants}.toml`。本次 aarch64 构建的 dep-info 列出 66 个编译输入，其中 **41 个在 rh_preexec 之外**：rh_core 5、rh_discovery 7、rh_hotpath 14、rh_quote 7、rust_fastpath 5、config 2，另有 `.git/HEAD`（由 rh_hotpath 的 build.rs 读取）；rh_preexec 内只有 `src/` 的 25 个。（独审 #5 勘误：原文误写为 63/38，分项不变。）清单里的 `worktree/rh_preexec/{rh_core,rh_quote,rh_hotpath,rust_fastpath}` 是**没有参与编译的旧副本**，而且其中 `rh_quote/src/leg_quote.rs`、`rust_fastpath/src/local_quote.rs` 与真正编译的外层版本不同（`diff -rq` 确认）。`rh_discovery` 和 `config/*.toml` 完全不在清单里 | 有人在评审之后改了 `worktree/rh_quote/src/leg_quote.rs`（热路径的报价数学），重新编译，并把新的 sha 交给一级 → `freeze.sh SOURCE-MANIFEST` 和 `FREEZE` 的"源码 = 清单"和"冻结前后不变"两道闸都过；包里的 `FROZEN-SOURCE-MANIFEST.sha256` 和 FREEZE-RECORD 声称源码已冻结，而终审记录绑定的 `reviewed_source_manifest` 也可能沿用这份不完整的清单 → 没有评审过的报价代码进入 live，没有任何闸报警。**现状**：BASE-FIX2 清单覆盖了外层 crate，315/321 OK，不同的只有本轮 5 个文件和 pytest 缓存，所以现在这个二进制不受影响 | 清单改为从 dep-info（`*.d`，构建产物自带）或 `cargo metadata --offline` 的路径依赖生成；至少要加上 `worktree/{rh_core,rh_quote,rh_hotpath,rust_fastpath,rh_discovery}/**/{*.rs,Cargo.*,build.rs,.cargo/config.toml}` 和 `worktree/config/*.toml`；把 rh_preexec 里那几个不参与编译的旧副本移出清单，或者在清单里明确标为不参与构建。修好之前，每次 freeze 前先做 `shasum -c BASE-FIX2-MANIFEST.sha256` 作为临时办法 |
| **SF-2** | SHOULD-FIX（仅 S2） | CO:429-437（监护只 WARN）、CO:444-448（exit 23 只看 `STARTED_OK`/`PORTS_OK`）；MON:38、416-419、561、638-639（读不到上限或账本时只报 UNKNOWN） | 一级的 BLOCKER-1 裁定指定 live-r3 监护作为 live 的守护，但 GO 起完监护后只 sleep 2 s，看一眼进程，失败只打 `warn "monitor not running"`，之后照样起对账器和签发器。监护起来了但 `live_broadcast_cap()` 读不到 runtime-config 时，上限退回 `BROADCAST_CAP_TODO_TIER1 = None`，累计上限规则变成永远只报 `UNKNOWN:` 告警，不会 TERM；账本路径或账本读不到时，"账本已停"规则也一样只告警 | (1) 监护启动后立刻因为 `target_identity()` 异常退出，例如 run.workdir 或 run.pid 竞争、系统 python3 有问题、O_EXCL 日志已存在 → GO 打 WARN → 签发器开始发 `level1_ok=true` 租约 → live 交易在没有 live-r3 监护的情况下进行。(2) 监护在跑，但首行是 `broadcast_cap: null` → 累计超过 20 也不会 TERM。主闸仍在：Rust 有 `SUBMIT_STARTED_BATCH_CAP_REACHED`（S:1420、1459），账本 stopped/unknown 时 Rust 拒租约（S:1418），所以这是纵深防御失效，不是直接资金漏洞 | `LIVE_MONITOR=live-r3` 时，在 GO 10a 之前加一道闸：监护进程在 N 秒后仍然存活，并且 `<run>/monitor-live-r3.jsonl` 首行 `live_r3.broadcast_cap == 20`、`extension_ledger` 不为 null；不满足就 exit 25，对账器和签发器都不起。或者把兜底上限设成 b2 常量 20，而不是 None |
| A-1 | 需关注 | S:1214（`due` 判定）、S:1278（只有 poll 刷新时钟）、SH:423（`recv_timeout(200ms)` 等头期间不 poll） | 100 ms 时间保底的时钟只在轮询 socket 时刷新，而主循环等下一个头的时候不轮询。于是只要两个头之间隔了 ≥100 ms（RH 的正常出块间隔），下一次空闲轮一开始就已经"到期"：只要恰好有两个头背靠背到达，就会强制处理控制面，而不是作者文档（CHANGES §4-5）写的"持续积压时"才触发 | 头 H1 在 t=0 处理完，空闲轮在 t=2 ms 轮询；H2 在 t=110 ms 到、H3 在 t=111 ms 到；H2 处理完后，t=112 ms 的空闲轮：`due`（110 ms ≥ 100 ms）且 H3 在等 → 强制轮先跑 `drain_ctl` 和一次 `poll(false)`，再处理 H3。代价：socket 空闲时是微秒级；恰好碰上签发器每 10 s 一次的租约连接（`g2_lease_issuer.py:35`）时，最多再加 1 ms（`IDLE_FRAME_WAIT`）和租约解析；settle 的读只在发送本来就被挡住时才会发生。另外 `idle_forced_rounds` 在正常运行时也会增长，**不能当作积压指标** | 时间保底改成以本轮连续让路的起点 `yield_streak_start` 计时，或者在主循环从 `recv_timeout` 醒来时刷新时钟；最低限度改文档。S1 之后看 readonly 实盘的 `idle_forced_rounds` / `max_idle_yield_span_ns` |
| A-2 | 需关注 | SH:1616（9642 reader 先启动）、SH:1630（R7 preflight）、SH:1635（`Sender::new`） | R3-1 只把**配置类**失败提前到连网之前。socket 锁或 bind 被占、钱包锁被占、探针文件已存在、R7 HTTPS preflight（`eth_chainId` 到 submit_url）失败这些情况，仍然发生在 9642 reader 线程启动之后 → 先连一次官方 feed 再退出。作者在未决 1 中已承认 | S2 GO 是 Rust `HttpSubmit` 第一次带 UA 打 `https://rpc.mainnet.chain.robinhood.com`。如果被 UA 过滤或 TLS 失败 → 进程退出 → 已经消耗了一次 9642 连接 → exit 21。只有一次，不重试，仍在现有硬线之内，但可以避免 | 把 `HttpSubmit::new` 和 `preflight()` 挪到 `reader_main` 启动之前（它不需要 feed）；如果可行，`Sender::new` 也提前 |
| A-3 | 需关注 | SH:474（每条 nodestate 事件行加 `sender_idle`）、SH:167（`events_max_mb=2048`） | `sender_idle` 大约 190 B/行。按 STATUS 实测的 34602 头/小时，事件文件每小时多出约 6.6 MB，约 158 MB/天，会更早撞到 `--events-max-mb` 上限；撞上后行被丢弃，live-r3 监护按事件判断的规则（单事件 >1、按事件累计）就看不到了，只剩每小时 rollup 的总数兜底 | 长时间运行（几天）的 live run | 改成只在值变化时写，或每 N 头写一次，或只写进 rollup |
| A-4 | 需关注 | `staging-r3/sandbox/run-sandbox.sh:17`（用 FIX2 占位二进制）；README §6 | cutover 的 DRY/GO/ROLLBACK 还没有在 Linux 上跑过，第一次运行就是盒上 DRY，GO 和 ROLLBACK 的第一次运行就是真实换装。真实 aarch64 二进制的 `--check-sender-config` 也还没在任何地方运行过（作者的 strace 用的是 x86 构建）。CSC_ARGS 和 JSON 字段我对照最终源码核过，是对齐的；PYCSC 解析器有沙盒单测 U2a-i | 盒上 DRY 才会暴露 /proc、ss、tmux、`stat %Hd` 等平台差异。fallback 设计是失败即关，所以最坏情况只是 DRY FAIL | 按 README 只在盒上先跑 DRY；GO 之前一级逐行看 DRY 输出 |
| A-5 | 需关注 | README S2.0、`GC3:543-548` | S2 的前置条件：R1 需要用户批准 `chmod 700 /home/ubuntu/ohio_research`；生产账本 genesis 由用户裁定；终审记录必须绑定 FIX3 的 r2 摘要（我在沙盒里用 bin `5e7d5715…` 加当前 python 算出 `ad0cbffffa15a92439f222dd5383f14500c31e919d0d98c798f4bdb932014b76`，与作者 §8.4 一致）；授权窗口在 **2026-10-21T19:38:20Z** 结束，之后 S2 DRY 必定 FAIL | — | 记入一级排期 |
| N-1 | NIT | S:914-916、S:1485-1487 | R3-7 的诊断 JSON（4 次 `head_view` 解析、clone，再加 candidate 对象）建在节点批次和签名之间的热路径上，submit 模式也一样；它落在 `tm.node_batch` 和 `t3` 之间，不计入任何分段，但计入 `candidate_to_would_sign` 和签名时延。微秒级 | — | 只在被拒时再构建 |
| N-2 | NIT | CO:394-397、413、444 | live GO 中，exe sha 不符、argv 缺项、钱包锁没看到被 NPID 持有，都只打 WARN，不进 exit 23 闸。概率很低，因为启动脚本在 exec 之前核了 SHA256SUMS | — | 把 exe sha 和必需 argv 加进 live 的 exit 23 闸 |
| N-3 | NIT | MON:119-123、635 | 累计上限只数 `broadcast_count`，而授权上限是 `max_submit_started`（submit_started 的口径）。submit 已开始但广播失败的那一笔不计入 | 上游 Rust 和 Python 都按 submit_started 卡上限，所以只是监护口径偏松 | 每个事件取 `max(submit_attempts, broadcast_count)` 累加 |
| N-4 | NIT | README S2.0 表、§4b；GC3:449-450 | 文档引用的 `g2_sender.rs` sha 是 `def40838…`（定稿前的版本）；§4b 说 CSC_ARGS 要"待 FIX3 定稿"再对齐。我对照最终版 `357f0584…` 核过：R1–R5 目录规则、clap 必填参数、CSC 输出字段全部一致 | — | 更新引用的 sha 和那段说明 |
| N-5 | NIT | S:1531-1535、SA:281 | R3-3 的模式参数由调用方自己声明：唯一的调用点在 `if self.kind == Readonly` 分支内部再传 `self.kind == Readonly`，等于同义反复。作为 crate 内的纵深防御可以接受 | — | 更彻底的做法是让 `AdmissionGate` 在构造时记住自己的模式 |
| N-6 | NIT | FZ:82-89 | live freeze 没有核 `--old-bin-sha`（g32s 的二进制）是否等于 `--binary-sha`。目前只能靠操作者正确填写 `--expect-r2-digest` 间接保证；盒上 DRY 的 old-check 也会兜住 | — | 加一行等式检查 |
| N-7 | NIT | MON:440-452 | 任何 argv 里含有对账器路径的进程都会让 `reconcile_alerts` 以为对账器在跑，例如 README S2.5 第 230 行那个 `grep -lqs "$P/python/g2_reconcile.py"` 循环本身 | 只影响告警 | 再匹配解释器路径，或只匹配 `-B <path>` 这种形式 |

---

## 3. 我实际跑过的命令与结果

| # | 命令（全部在 scratchpad 的 `rv4/` 下，或只读） | 结果 |
|---|---|---|
| 1 | `shasum -a 256 -c BASE-FIX2-MANIFEST.sha256`（W3，只读） | 315 OK / 6 FAILED = 3 个 Rust 文件 + 2 个 Python 文件 + `.pytest_cache/nodeids`；没有新增或缺失的源文件（另做了 comm 比对，只多出 `CHANGES-R3-FIX3-PY.md`） |
| 2 | 对 W 的同路径做 `diff -u`：3 个 Rust 文件和 `g2_reconcile.py` | 非测试改动逐块审过，与作者说明一致（§1 第 2-5 项） |
| 3 | `rsync python/ worktree/ → rv4/w3copy`；`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -rs -p no:cacheprovider tests` | **103 passed, 2 skipped**：一个是 Rust 往返夹具不在，一个是本机没有 staging 包，与作者相同 |
| 4 | `bash W3/staging-r3/sandbox/run-sandbox.sh rv4/sbx1`（原样复跑） | **TOTAL expected=95 unexpected=0**，rc=0，耗时 48 s。运行前后：staging-r3 全部 111 个文件的 sha 完全相同；`find W3 W <b2 staging> -newer marker` 为空，W、W3 没有被写入 |
| 5 | 改过的沙盒副本（`rv4/w3copy/staging-r3/sandbox/run-sandbox.sh`）：主冻结改用**真实 FIX3 二进制 `5e7d5715…`**，走 auto CSC，并加了 4 条断言 | 98 PASS / 1 UNEXPECTED。唯一的 UNEXPECTED 是 M3：它用占位二进制配 FIX3 的 `--expect-r2-digest`，是我改动带来的副作用，反而说明 r2 摘要闸确实起作用。freeze 输出 `CHECK_SCFG=1 (src=1 bin=1 opt=auto)`，两份 cutover 都是 `CHECK_SCFG="1"`，r2 摘要 `ad0cbfff…`，g32_configs check、live preflight 和 old-check 全部 OK |
| 6 | Python 变异（副本，`rv4/pymut/`）：P1 内容错也重试 / P2 去掉等回执上限 / P3 回执后上限改成 4 / P4 把 `RPC_JSON_INVALID` 当传输错 / P5 传输错重试前不停顿 | 5/5 **KILLED** |
| 7 | 监护变异（副本，`rv4/monmut/`）：M1 `>`→`>=` / M2 去掉 `aborted` / M3 单事件 `>1`→`>0` / M4 对账器缺失从告警变成 stop | 4/4 **KILLED**；未改的原版 16/16 OK |
| 8 | 冻结件核对：`shasum` / `file` / `grep -a -c` | `staging-r3/frozen/g2-live-shadow` = `target-aarch64/.../g2-live-shadow` = `5e7d5715…`，aarch64 static stripped；包含最终版的字符串 `BATCH_C_HEAD_DIFFERS`、`FINAL_HEAD_MOVED`、`preflight_heads`、`ADMISSION_REWIND_NOT_READONLY`、`CONFIG_PATH_PARENT_COMPONENT`、`idle_forced_rounds`、`sender_idle_final`、`probe_same_fs`、`check-sender-config`，不是被取代的 `74e19d9f` 那一版 |
| 9 | 解析 dep-info（`g2-live-shadow.d`，只读） | 66 个编译输入，41 个在 rh_preexec 之外（#5 勘误，原误写 63/38），rh_preexec 里的旧副本 0 个 → SF-1 |
| 10 | `diff -rq worktree/<crate> worktree/rh_preexec/<crate>` | `rh_quote/src/leg_quote.rs`、`rust_fastpath/src/local_quote.rs` 内外两份不同 → SF-1 |
| 11 | `grep` 渲染后的两份 cutover，查 `kill -9|KILL|pkill|kill-server|secrets|rm` | 只出现在注释里（声明"不做"的那几行） |
| 12 | 对照：r2 的 `t1o-cutover-g32r.sh`、`monitor_first10_r2.py`（g32r 包实装版） | r2 的检查在 r3 中全部保留；r2 监护模板替换 BASE 后与 g32r 实装版逐字节相同 |

没有跑 `cargo test`。原因：本机是 macOS，`flock` 在非 Linux 平台上直接返回 Unsupported（SA:473-476），sender 的单测在 Mac 上跑不了。Rust 测试结论依据作者 amd-mi50 的日志：`test-lib-bins-final.log` 为 221 过 / 2 个已知旧失败；变异日志 18/18 KILLED。

---

## 4. 未覆盖范围

1. 没有在 Linux 上执行 cutover.sh（DRY/GO/ROLLBACK），只做了静态审读；盒上的巡检脚本 `t1l-check-and-restart.sh` 和日志器本地没有副本，没有审。
2. 没有独立重编 aarch64 二进制来复核可复现性：构建要用 `g2-live-aarch64-build-v31-universe-20261016T0355Z/cargo-home`，cargo 会改写其中的 `.global-cache`，这是第三方目录。二进制的来源依据：作者两次重编逐字节相同；冻结件与构建产物 sha 相同；最终版的字符串都在；dep-info 里的源文件与 BASE 清单加本轮 3 个改动吻合。
3. 没有在真实节点上跑 `--sender-readonly`/`--sender-submit`；R3-7 只在 FakeNode 和原始 JSON 下验证过（作者的局限 1）。
4. 没有用盒上真实的终审记录、生产账本和授权文件跑 live preflight（沙盒里是合成的）。
5. 没有审本轮没碰到的 R2 代码，也没有审兄弟 crate 的内容（它们与 FIX2 逐字节相同）；b2 Python 只抽查了与传输错误分类有关的部分（`arb_runtime_adapter.py:268-290、1113-1195`）以及 `load_authority`、`asset_identities`。
6. `ctrlc` 对 SIGTERM 的处理方式，以及 TERM 落在 reserve 和 submit 之间时的收尾，属于既有设计，本轮没有改动，没有深入审。

---

## 5. 审查时各被审文件的 sha256

W3（被审）：
```
357f05844389d8ae278eb698ff74f3512af234c9bd350dc339826d81884990ec  worktree/rh_preexec/src/g2_sender.rs
143b958aa96af35333199e0c86115a089fadb2a4616bd752ccad961e9964887d  worktree/rh_preexec/src/g2_stage_a_runtime.rs
aba33fb859e23533758f0baa47b3255feba96ad3ae5312b88659da72e6019bcb  worktree/rh_preexec/src/bin/g2_live_shadow.rs
352dace04d1e4228406d03e49ddb1d6c2e3e0e7c314945a983684adbff3d2bdf  worktree/rh_preexec/Cargo.toml
8ae6f7c6f3c88a889e44a867dfce8bc12dbb5bff623a3cc1c373d7a7242c5140  worktree/rh_preexec/Cargo.lock
a7d5ef90ca49ebbc1f7055b8d7a3e41415596d1d3f2ceb583c522fda7bba2481  python/g2_reconcile.py
c00c01af396541eae333420881363a63fb0965352bbdea92b771cb8295a18330  python/tests/test_g2_reconcile.py
59fc513c1454627bfcd5e330cfca76b5f491c0d0d047eddb825ad9a49f01c15b  CHANGES-R3-FIX3-RUST.md
c3fd21515be5aaa6adeb97436fd2945b1b0b557b19dbf3a0ec889b4382532798  python/CHANGES-R3-FIX3-PY.md
4d7cf9a4832e17c88f7c9f1e0abb6c8a1a6fcad7c8e5972bd657723017b5950e  reports/R3-RUST-TEST.md
cc9d6942ccff610748178aa75073e6b805d70fce7b41bcd3c439a39a62450691  reports/R3-PACKAGING-SANDBOX.md
dd189b79a81cc0998c558a1610bc7dda95fd605927aa55ab98a071e7299c447f  BASE-FIX2-MANIFEST.sha256
c750597aa5b912736f92bc6527fed5cea6f4a00f7825f3dc6c5b7584da050ad3  STATUS-T1P_CN.md
7c4d31e89316f17522f0077cca38b46cfe84e9d43a6ad77ba0922b997b229d1b  staging-r3/README-CUTOVER-R3.md
a391865784eeb50733071673f4cb77131178c595a0095bb35baab74649388b38  staging-r3/cutover.sh
8962fd18ea4c16919875b34f696eb0f6dc19d67002cfef6d773f677d9953c217  staging-r3/freeze.sh
fa3792fd483ced2fd02ccc8d985d9a55d9501070236a6cea04b74aa2505f8cfb  staging-r3/deploy-params.json
5108abc3f1d416e3c6aaf3a5305d050f606ac59eae8b0056fb08648b5661c8ac  staging-r3/code-registry.json
5729164b696099810d9d614cce16cfe95bfebbb58da5cd6b18c5a62f45d35253  staging-r3/tools/g32_configs.py
d71f732ba15f8ad62c2b1c86ea019c64e6a35e4a026fc313804a099e6a75f1b6  staging-r3/tools/g32_live_preflight.py
560a74d57a3ea07e526cb44ddf311f55c42ab5d1bbbc15ac1deb8e8faf47be62  staging-r3/pkg-template/bin/start-live-shadow.readonly.sh
f18cd3a6201a2a42cf303f10d031b30c96c550ef75f0b079a7b0b2d24e9bec61  staging-r3/pkg-template/bin/start-live-shadow.live.sh
ec0698b48ad2dfb927781355cfda7217c2d2f212d3562684a8df0605d8cb80b6  staging-r3/pkg-template/config/live-shadow.conf
7697ddc7a545e8cfbeacf7119fe805031610f8cbafb78a2562af2c05ea72112c  staging-r3/pkg-template/config/sender-config.template.json
f0c0518758558705cde2904c20def01be31b95dd97db0e307e5ed5e4dee052b9  staging-r3/pkg-template/config/g2-python.template.json
01eb2e06e6f63bf59f737e1b71f66fe34a8bfc35cd851c6bda21447cf65b880e  staging-r3/pkg-template/materials/monitor_first10_r2.py
297ce228dee8454099566bd6f9bba473dc5210013044332f6c1a8449fb22b0ef  staging-r3/pkg-template/materials/monitor_live_r3.py
310a84702cf9a47c23bef617bfac891ece66d6c2ab8833de53b296d5e64ce1a5  staging-r3/tests/test_monitor_live_r3.py
ff85474a1f1499f0029e29c58c7bd8b944335efd735e38087c2f3a42abf77896  staging-r3/sandbox/run-sandbox.sh
0281886768b7a059cbcd3d568d33ad89384831672a19ded782a17a37c0d9a88e  staging-r3/inherit-g31h/INHERIT-SHA256SUMS
5e7d57152d6acf0265077a749ef7f69f84a97fdd466a1c5b7fc59ead95c46973  staging-r3/frozen/g2-live-shadow
```
W（对照基线）：
```
185789262c910023cd90435d3986301da309cd410246f68d146a1e59b7b10ca6  worktree/rh_preexec/src/g2_sender.rs
d3bf2ad8daedeb85150965506d606e04c90a13415b99047462f5f3150892fdc4  worktree/rh_preexec/src/g2_stage_a_runtime.rs
6993893fcfb3549fbe0d5bc61f0e7242f6d9e4510fb0312d7e9ff68bd5276ccc  worktree/rh_preexec/src/bin/g2_live_shadow.rs
4d355588c8232464e5adae0dee0d76466216b307d382ad9eb703393a9aef3d67  python/g2_reconcile.py
26bd78a3d2c441309b297663c7afb78e173c034ddb6cd2f14460f20920763fd0  staging-r2/t1o-cutover-g32r.sh
20979e86123d4133c1658eb28ee04110732dc11f04f1156208c2e2d8f175161e  staging-r2/freeze.sh
fc38bd1e72348f44c0d08f5b9cbeb4630535191beeb30e5f5f53f80582f3856b  reports/R2-REVIEW-3.md
```
