# P4-pre (d)：LIVE_STOP / kill 全链演练（Rust send chain + Python bridge）

分支 `r20/rust-p4d-killchain`，基线 `5e6d7de`。所有数字来自 2026-10-06 本机（macOS，debug test-mock harness + 真实 bridge `origin/r20/hotpath-bridge` @ `80d15f6658fdea89acfdab9f2fe156077e3ac255`）的实际运行；节点复跑见第 5 节。

## 1. 停止路径表（file:line 均已在本分支 HEAD 用 `grep -n` / `git show` 核对）

必需结果（每行共同要求）：停止条件之后不再有新单；在途单跟踪到 outcome 或上报 `expired_unknown`；`halted{reason}` 在退出前冲刷给 bridge；退出码非 0；journal 可供重启对账。

| # | 停止条件 | 代码路径（file:line） | 实际行为（由测试/演练观测） | Rust 测试（`rh_submit/tests/test_stop_paths.rs`） | 结果 |
|---|---|---|---|---|---|
| 1 | LIVE_STOP，空闲 | 看门狗线程 `rh_submit/src/bin/rh_ctl_harness.rs:824-848`（20 ms 轮询 `gate.is_kill_file_present()`，`gate.rs:279`），`gate.halt("LIVE_STOP_PRESENT")`；主循环 `drain_and_exit`（`rh_ctl_harness.rs:482`） | halted 冲刷，退出码 1，journal 无 open 单 | `test_stop_path_1_live_stop_idle` | PASS |
| 2 | LIVE_STOP 在 check_and_reserve 与 commit_sent 之间 | `rh_submit/src/submitter.rs:392`（`if self.is_halted() \|\| self.gate.is_kill_file_present()` → `gate.abort`，`gate.rs:573`）；test-mock 钩子 `RH_TEST_HOOK_BEFORE_COMMIT`（`submitter.rs:380` 起） | permit 中止，未提交，无 order_sent，journal open=0 | `test_stop_path_2_live_stop_between_reserve_and_commit` | PASS |
| 3 | LIVE_STOP 在 commit_sent 与 send_raw 之间 | `submitter.rs:428`（commit 后复查）→ `gate.report_outcome(NotIncluded, worst_case_wei…)`（`submitter.rs:436`）→ `gate.halt` | 已发 order_sent，随后 `order_outcome{not_included}`（耗费按 worst_case 记，见 §6 风险 R2）+ halted；未广播；journal open=0 | `test_stop_path_3_live_stop_between_commit_and_send` | PASS |
| 4 | LIVE_STOP 在发送后、outcome 前 | 看门狗 halt；在途单继续走 aux outcome worker（`rh_ctl_harness.rs` aux 线程；`drain_and_exit` 先等 `gate.has_in_flight()` 清零，最多 30 s） | halted 先到，随后 `order_outcome{success}`；退出码 1 | `test_stop_path_4_live_stop_after_send_before_outcome` | PASS |
| 5 | bridge 心跳 >3 s | `gate.rs:291`（`is_heartbeat_timed_out`，阈值 3 000 000 000 ns）+ 看门狗 `rh_ctl_harness.rs:839`（需 `--halt-on-heartbeat-timeout`） | halted{HEARTBEAT_TIMEOUT}，退出码 1 | `test_stop_path_5_heartbeat_timeout` | PASS |
| 5b | bridge 断连 | `gate.rs:889`（`mark_connection_lost` 置 `connection_lost`）+ 看门狗 `rh_ctl_harness.rs:836`（需 `--halt-on-disconnect`） | 无对端可冲刷 halted；原因写入 `events.jsonl`；退出码 1 | `test_stop_path_5b_bridge_disconnect` | PASS |
| 6 | governor_ok=false | `gate.rs:858`（`governor_ok = false treated as revoke per spec`）；下单被 `RefusalReason::GovernorNotOk`（`gate.rs:429`）拒 | 不 halt、不退出（租约撤销即停发）；窗口 7 s（>3 s 节拍）内无新 order_sent，进程保持存活 | `test_stop_path_6_governor_ok_false`，`test_stop_path_6b_no_new_order_after_governor_not_ok`，对照 `test_stop_path_6c_control_second_order_flows` | PASS |
| 7 | revoke_lease | `gate.rs:832`（`revoke_lease`）；下单被 `NoValidLease`（`gate.rs:445`）拒 | 重发 hello；心跳保持新鲜时第二单被 `NoValidLease` 拒，窗口内无 order_sent | `test_stop_path_7_revoke_lease`，`test_stop_path_7b_no_new_order_after_revoke_lease` | PASS |
| 8 | SENDER_HALTED | 看门狗 `rh_ctl_harness.rs:828-830`（`latch.is_halted()` → `gate.halt("SENDER_HALTED: …")`）；`submitter.rs:228-237` 预检 | halted{SENDER_HALTED: …} 冲刷，退出码 1 | `test_stop_path_8_sender_halted` | PASS |
| 9 | JOURNAL_FULL | `gate.rs:474`（`self.halt("JOURNAL_FULL")`，紧接 `journal.is_full()` 检查） | Gate 层与整链（harness，`--test-journal-capacity-bytes`，仅 test-mock）均 halted{JOURNAL_FULL}，退出码 1 | `test_stop_path_9_journal_full`，`test_stop_path_9b_journal_full_through_harness` | PASS |
| 10 | FUNDS_RING_FULL | `gate.rs:336`（`emit_funds_event` 失败 → `halt("FUNDS_RING_FULL")`） | Gate 层：填满环后下一次发射 halt，之后不再放行新单。**无整链覆盖**：ring 容量不可经 harness 配置 | `test_stop_path_10_funds_ring_full`（Gate 层，重试≤200 次以避开 2 ms 写线程排空窗口） | PASS（仅 Gate 层） |
| 11 | SIGTERM | 信号处理 `rh_ctl_harness.rs:811-814`（`gate_sig.halt("SIGTERM")`），退出码 143（`rh_ctl_harness.rs:1202`） | halted{SIGTERM} 冲刷；在途单仍跟踪到 outcome | `test_stop_path_11_sigterm`，`test_stop_path_11b_sigterm_with_order_in_flight` | PASS |
| 12 | SIGKILL | 无代码路径（内核终止）；恢复靠 presend journal | 重启后 hello.open_orders 含 intent 已落盘、未发送的 `syn_0` | `test_stop_path_12_sigkill` | PASS |

**测试内置 deadline**：每个起子进程的测试都有 `ChildGuard`（`test_stop_paths.rs` 顶部）：45 s 看门狗在超时后 SIGKILL harness 并以非 0 退出整个测试进程（hang == FAIL），panic/结束时 Drop 也会 SIGKILL 子进程，不留孤儿。

## 2. R1：逐个运行结果与 hang 根因

初始 WIP（ec74136）逐个 `perl alarm` 运行（60 s 闹钟，rc=142 即闹钟超时 = HANG）：

| 测试 | 初始结果 | 根因 | 分类 |
|---|---|---|---|
| 1 idle LIVE_STOP | HANG | `drain_and_exit(…, None, aux_handle.take(), …)`：主线程仍持有 `aux_tx`，aux worker 的 `recv()` 永不返回，`join()` 永久阻塞（`sample` 栈：`drain_and_exit` → `JoinHandle::join`，修复前 `rh_ctl_harness.rs:480`）。**空闲 halt（LIVE_STOP/SIGTERM/HEARTBEAT_TIMEOUT 等）从不退出进程** | (b) 产品 bug（安全）|
| 2 reserve→commit | HANG | 测试夹具：阻塞式 stderr 读取等 `RH_TEST` 标记；订单未被触发，因（i）租约 `max_orders: 5` 违反协议上限 3（`rh_ctl/src/types.rs:356`，授权被静默忽略）；（ii）合成单未按 `kill9` 同法重打 now/head/nonce | (a) 测试夹具 |
| 3 commit→send | HANG→FAIL | 同 2；修好后：测试假设 `order_outcome` 先于 `halted`，实际 `halted`（看门狗，几 ms）先到、`order_outcome` 约 800 ms 后到，先 `read_msg_of_type("order_outcome")` 消耗了 halted 再等 halted → EOF | (a) 测试夹具（用 `collect_msgs` 不依赖到达顺序）|
| 4 after send | FAIL | 同 2（order_sent 不来） | (a) |
| 5 heartbeat | HANG | 同 1（drain join） | (b) |
| 6 / 7 | PASS | – | – |
| 8 sender halted | FAIL | 同 2 | (a) |
| 9 journal full | PASS | – | – |
| 10 funds ring | FAIL | 未发 heartbeat → `GovernorNotOk` 拒绝；且 ring 被 ~2 ms 写线程排空，填满后经 `commit_sent`（含 fdatasync）窗口已空 → 改为填满后立即触发无 fsync 的拒绝路径并重试 | (a) |
| 11 sigterm | HANG | 同 1 | (b) |
| 12 sigkill | HANG | 同 2（阻塞 stderr 读取） | (a) |

产品修复（commit `3e53203`）：
- `drain_and_exit`：把仍在主线程手里的 `aux_tx` 传入（`rh_ctl_harness.rs` 空闲/结束两处调用），aux 线程 join 改为有界（5 s，用 `is_finished()` 轮询）；另加 10 s 绝对退出后备线程（`drain-exit-backstop`，`rh_ctl_harness.rs:492`），任何阻塞都不能让 halted 的进程永不退出。
- 回归覆盖：测试 1/5/11/11b 在旧代码下会 HANG（上表实测），在新代码下通过；且有 45 s deadline，将来回归会 FAIL 而非 hang。
- `submitter.rs`：post-commit 停止路径的 `report_outcome` 结果不再被 `let _ =` 吞掉，未结算时打印到 stderr。

## 3. 整链演练（`ops/hotpath/drill_kill_chain.sh`）

脚本：debug test-mock harness（mock-live，loopback mock sequencer/RPC）+ 从 `git archive $BRIDGE_REF tools` 解出的真实 bridge（`--accept-mock-live --grant-leases`，governor 用 CLI 参数，kill-switch 文件与 harness 的 `LIVE_STOP` 为同一路径，`LIVE_TRADING=true` 仅导出给 bridge 子进程），全部在 `WORK_ROOT` 临时目录（拒绝 `/home/ubuntu/rh*`）。每个场景独立 state，触发一个停止条件，收集 `ctl_trace.jsonl`、`events.jsonl`、`bridge_events.jsonl`，并用同一 state 重启 harness 读取 `hello.open_orders` 作为 journal 一致性探针。表格中所有 PASS/FAIL/N/A/DEGENERATE 由数据计算，触发点未到达则标 DEGENERATE 并排除出总判。

本机实际运行结果（11 个场景，0 个 DEGENERATE，3 个 FAIL；`SUMMARY scenarios_run=11 valid=11 failed=3 degenerate=0 passed=8/11`）：

| 场景 | 结果 | 失败项（计算所得） |
|---|---|---|
| s1 空闲 LIVE_STOP | PASS | – |
| s2 reserve→commit | PASS | – |
| s3 commit→send | **FAIL** | bridge 未结算在途单：`sent=1 settled_by_bridge=0 unsettled=['syn_0']`，bridge 已记 `ORDER_SENT_RECORDED`，bridge 退出码 1 |
| s4 发送后 outcome 前 | **FAIL** | 同上（`sent=1 settled_by_bridge=0`） |
| s5 SIGTERM（空闲） | PASS | – |
| s6 SIGKILL harness | PASS | 重启探针 `open_orders=['syn_0']`，bridge 记 `CONNECTION_CLOSED` 并退出 1 |
| s7 SIGKILL bridge | PASS | harness `BRIDGE_DISCONNECTED` 记入 events.jsonl，退出 1 |
| s8 bridge 沉默 >3 s（SIGSTOP） | PASS | harness `HEARTBEAT_TIMEOUT`，bridge 随后读到 halted 并退出 1 |
| s9 bridge governor kill file | PASS | bridge `LEASE_REVOKED reason=GOVERNOR_NOT_OK_OR_KILL_FILE`，窗口内无新单，harness 存活（不 halt） |
| s10 SENDER_HALTED | **FAIL** | 同 s3：`settled_by_bridge=0 unsettled=['syn_0']` |
| s11 JOURNAL_FULL | PASS | – |
| FUNDS_RING_FULL | NOT RUN | ring 容量不可经 harness 配置，仅 Gate 层覆盖 |

跨场景计算（脚本输出）：线上共 `rx=25` 个 bridge 心跳，其中 `lease_id=null` 18 个，Rust 接受（`events.jsonl` heartbeat）7 个；`rx-accepted=18`，与 null 个数之差 `0`。

## 4. 演练暴露的跨组件发现（均为 bridge↔Rust 接口问题，本分支未改 bridge）

**F1（高）：bridge 收到 `halted` 即退出，在途单永远得不到 bridge 侧结算。** `hotpath_bridge.py:977-985`：`handle_halted` → `self.halt(f"RUST_HALTED: {reason}")`；`run()` 的循环条件 `while not self.stop_requested and not self.halted …`（`hotpath_bridge.py:1146`）一旦 halted 立即结束。Rust 端的 outcome 在 halted 之后约 0.8–4 s 才产生，此时 bridge 已断开：harness `events.jsonl` 有持久化 outcome（s3 `not_included`，s4 `success`，s10 `success`），但 bridge 的 governor 仍保留该单预留；重启后 `hello.open_orders` 为空（journal 已记 outcome），bridge 无法对账，只能靠 governor reservation TTL 到期当作 `expired_unknown`。需要 bridge 在 `RUST_HALTED` 后继续收取在途单 outcome（或 Rust 在 halt 时先送 outcome 再 halted），属于 bridge 分支/协议决策，未在此处修改。

**F2（中）：bridge 的 `lease_id: null` 心跳被 Rust 解析器静默丢弃。** bridge 在无活动租约时发 `lease_id=None`（`hotpath_bridge.py:1012`），而 Rust `get_string(map, "lease_id")`（`rh_ctl/src/types.rs:417`）只接受字符串，解析失败走 `Err(_) => {}` 静默忽略。演练数据：18/18 丢弃与 null 个数相符。后果：无租约/租约撤销期间 Rust 的心跳时间戳不更新；若启用 `--halt-on-heartbeat-timeout`，bridge 撤销租约后 3 s 即会误 halt（`has_heartbeat` 只在首个有效心跳后为真，所以 s8 需等到出现有效心跳后再 SIGSTOP 才有意义）。修复方向（需协议决策）：Rust 接受 `lease_id: null` 作为空串，或 bridge 在无租约时发空字符串。

## 5. 节点上复跑

```bash
cd <repo checkout of r20/rust-p4d-killchain>
git fetch origin r20/hotpath-bridge
(cd rh_submit && cargo build --features test-mock)          # debug，test-mock；release 构建不含这些钩子
WORK_ROOT=/tmp/rhkd bash ops/hotpath/drill_kill_chain.sh   # 全部场景
bash ops/hotpath/drill_kill_chain.sh --list                  # 场景列表
WORK_ROOT=/tmp/rhkd bash ops/hotpath/drill_kill_chain.sh --scenarios s3_stop_commit_send,s4_stop_after_send
```

要求：`python3 ≥ 3.11`（bridge 用 `tomllib`），`git` 可见 `origin/r20/hotpath-bridge`（或设 `BRIDGE_SRC=<含 tools/live/hotpath_bridge.py 的目录>`）。脚本退出码：全部有效场景 PASS 才为 0；本分支当前为 1（F1 暴露的 3 个 FAIL，属预期的负结论，不是脚本缺陷）。**不要在节点的真实 state / `/home/ubuntu/rh` 下运行**（脚本会拒绝该路径，bridge 的 mock-live 预检同样会拒绝）。

## 6. 未决风险

- R1（F1）：见上，bridge 侧在途单结算缺口。
- R2：post-commit 停止（行 3）时 `commit_sent` 已推进本地 nonce 并按 `worst_case_wei` 记账，但交易未广播：重启后若链上 pending nonce 小于本地期望 nonce 会出现 nonce 缺口；outcome 以 `gas_spent_wei = worst_case_wei` 保守记账。本任务未改动该语义，需单独决定（重启对账以链上 nonce 为准）。
- R3（F2）：心跳 null lease_id 被丢弃。
- R4：行 6/7（governor_ok=false / revoke_lease）按现有 Gate 语义是「撤销租约、停发、不 halt 不退出」，与任务描述里「退出码非 0」不同；测试按实际语义断言「窗口内无新单且进程存活」，如需 halt 须产品决策。
- R5：FUNDS_RING_FULL 仅 Gate 层测试，且并行任务正在修 rh_ctl ring 多生产者数据竞争，本分支未改 ring。
- R6：`halt_on_disconnect` / `halt_on_heartbeat_timeout` 默认关闭（仅 harness 参数），生产默认行为需在 P4 接入真实 rust 进程时单独确认。
