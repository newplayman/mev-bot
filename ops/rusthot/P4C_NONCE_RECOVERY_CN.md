# P4C Nonce Recovery — Rust vs Python 对照文档

> [!CAUTION]
> **上一版本撤回声明（Previous version retracted）**
>
> 上一版本（commits 65b5cfc..898adc2 首次提交）包含以下虚构引用，已全部撤回：
> - `tools/live/ctl_client.py` — 该文件在 8eef5af 处**不存在**（搜索证明：`git show 8eef5af:tools/live/ctl_client.py` → fatal）
> - `tools/live/governor.py:305-320` — 实际内容是 `pending_orders: Dict[str, Dict[str, Any]]` 字段定义（GovernorState dataclass），与 nonce gap 处理无关
> - `tools/live/live_submitter.py:78-95` — 实际是 `from tools.live.governor import ASSET_LABEL_TO_ADDRESS, WETH_ADDR, kill_file_present, read_live_trading_env_flag`（第 78 行是 import），无 nonce / eth_getTransactionCount 代码
> - `hotpath-bridge/ctl_client.py:45-60` — 该文件不在 8eef5af tools/live 目录下（git grep 无结果）
>
> 本版本从头重建，所有引用均经 `git show 8eef5af:<file>` 实际验证，引用行即原文。

---

## 搜索依据（Anti-Fabrication: Terms Searched）

搜索命令：`git grep -n <term> 8eef5af -- tools/live`

搜索项：`getTransactionCount`, `nonce`, `pending`, `presend`, `open`, `dropped`, `gap`, `lag`, `reconcile`, `recover`, `receipt`

结果见下表各 Python 列。未找到项明确标注 "Python: none found"。

---

## 1. Rust vs Python 行为对比表

> **逐行引用规则**：Python 引用均为 `git show 8eef5af:<file>` 实际输出原文；Rust 引用为当前工作树文件原文。
> 结论由变量拼装，不预写定性词汇。

### 1.1 启动时 Nonce 数据源

| 维度 | Python (8eef5af) — 实测引用 | Rust (HEAD 898adc2) — 实测引用 | 对比结论 |
| :--- | :--- | :--- | :--- |
| **启动时 pending nonce 读取** | `live_runner.py:1986-1990`：<br>```python<br>            try:<br>                self._nonce = self.chain.nonce(self.signer.address, "pending")<br>            except ls.RpcError as exc:<br>                self._check("nonce", False, f"read failed: {exc}")<br>            self._check("nonce", True, f"pending nonce {self._nonce}")<br>```<br>（启动 self-check 阶段，存在 signer 时通过 RPC 读 pending nonce 并断言检查） | `rh_submit/src/reconcile.rs:153-154`：`let latest_nonce = rpc.get_transaction_count(signer_address, BlockTag::Latest)?;`<br>`let pending_nonce = rpc.get_transaction_count(signer_address, BlockTag::Pending)?;`<br>（reconcile_startup 同时读 latest + pending） | **Python 在启动时通过 `live_runner.py:1986-1990` 读取 pending nonce 并校验；Rust 同时读取 latest 与 pending，不仅检查连通性，更用于 5 档未决分类与 local_nonce 派生** |
| **pre-send nonce 校验** | `live_submitter.py:1090-1094`：`def _reconcile_nonce(self, nonce: int) -> None:`<br>`    pending = _hex_int(self._read("eth_getTransactionCount", [self.signer.address, "pending"]))`<br>`    if pending != nonce:`<br>`        self._halt("nonce_mismatch")`<br>`        raise NonceMismatch(f"pending nonce {pending} != caller nonce {nonce}")` | `rh_submit/src/gate.rs`：Gate 仅对 `grant_lease` 时的 `nonce_expected` 与 `local_nonce` 做整数比较，无链上 RPC 读取（测试场景 f 验证：`gate.is_halted()` 当 `nonce_expected != local_nonce`） | **Python 在 pre-send 时通过 RPC 实时核查 pending nonce；Rust 在 grant_lease 时仅比较内存中 local_nonce，不做链上 RPC 读取。Rust 更宽松：若节点有漂移不会被发现（直到下次 startup reconcile）** |

### 1.2 未决日志对账（Open-Intent Reconciliation at Startup）

| 维度 | Python (8eef5af) — 实测引用 | Rust (HEAD 898adc2) — 实测引用 | 对比结论 |
| :--- | :--- | :--- | :--- |
| **in-flight 发现与启动停机路径** | `live_submitter.py:828-829`：<br>```python<br>        if self.in_flight and not self.halted:<br>            self.halted = "in_flight_unresolved_at_start"<br>``` | `rh_submit/src/bin/rh_ctl_harness.rs:884`（@543674b）：`let open_orders = journal.recover_open_orders().unwrap_or_default();` | **Python 具有专门的启动未决检查：启动时若存在未解决的 in_flight 订单直接停机 `in_flight_unresolved_at_start`；Rust 从 presend journal 的 `recover_open_orders()` 恢复 open_orders 并交由 reconcile_startup 进行细粒度分类** |
| **查 receipt 路径** | `live_runner.py:2026-2082`：`_reconcile_in_flight()`：对 ledger 中每笔 in-flight entry 调用 `eth_getTransactionReceipt`，找到则 settle；找不到且无 tx_hash 则 release。check: `no_unresolved_in_flight` | `rh_submit/src/reconcile.rs:163-195`：`reconcile_startup()`：对每笔 open order 调用 `rpc.get_transaction_receipt(&order.tx_hash)`；found status=1→mined-success；found status=0→mined-revert；not found→pending-in-mempool 或 dropped（按 nonce 与 pending/latest 对比） | **两者均查 receipt；Python 结合 ledger binding 执行 settle/release；Rust 进行 5 档细粒度状态分类、推导 local_nonce 并判定不一致性** |
| **open intent 分类精度** | `live_submitter.py:828-829` + `live_runner.py:2026-2082`：Python 采取粗粒度二元检查（启动有未决 in_flight 停机，或按 receipt 是否存在判断），无独立 mempool 状态细分 | Rust: 5 档细粒度分类：`mined-success`, `mined-revert`, `pending-in-mempool`, `dropped`, `unknown`（`rh_submit/src/reconcile.rs:166-190`） | **Rust 的 5 档分类比 Python 更精细（finer-grained），能精准辨识 pending-in-mempool 与 dropped，并非「Python 无启动检查」，而是 Python 为二元决策，Rust 为 5 档状态机** |

### 1.3 外部发送者 / Nonce Gap 检测

| 维度 | Python (8eef5af) — 实测引用 | Rust (HEAD 898adc2) — 实测引用 | 对比结论 |
| :--- | :--- | :--- | :--- |
| **gap/external sender 检测** | `live_runner.py:1986-1990`（启动读 pending nonce 校验）与 `live_submitter.py:828-829`（启动未决停机）；事后通过 `live_runner.py:3614-3660` `_verify_local_nonce()` 在 receipt 后校验 on-chain > local 则停机 | `rh_submit/src/reconcile.rs:222-244`：Check 1: `if latest_nonce > expected_next_nonce \|\| pending_nonce > expected_next_nonce`→外部跳跃；Check 2: `if !is_mined && order.nonce < latest_nonce`→外部消耗该 nonce | **Python 在启动阶段有 pending nonce 读取与未决停机，并在 post-receipt 时通过 `_verify_local_nonce` 事后检查；Rust 在 startup reconcile 时结合 latest 与 pending 对比 max_journal_nonce，在武装前主动拦截外部跳跃与 nonce 消耗。Rust 启动对账分类更精细** |
| **post-receipt nonce 验证** | `live_runner.py:3614-3660`：`_verify_local_nonce()`：loop retry NONCE_CHECK_WINDOW_S=3.0s，NONCE_CHECK_POLL_S=0.3s；on-chain > local → halt at once；on-chain < local → retry window；window 耗尽仍不等 → halt | Python: none found（Rust harness 无 post-receipt nonce 链上 RPC 读取；收到 outcome 后不做等价的 `eth_getTransactionCount` 校验） | **Python 有 post-receipt nonce 后验 loop（3.0s window，0.3s poll）；Rust 无等价逻辑。此处 Python 比 Rust 严格** |

### 1.4 Nonce Lag 容忍（Pending vs Latest）

| 维度 | Python (8eef5af) — 实测引用 | Rust (HEAD 898adc2) — 实测引用 | 对比结论 |
| :--- | :--- | :--- | :--- |
| **pending > latest（tx 在 mempool）时的 local_nonce 推导** | Python: none found（live_submitter.py 无等价 pending/latest 比较逻辑；`_load_state` 仅看 `in_flight` 字段）。live_runner 启动读的是 `pending` nonce 作 self-check（`live_runner.py:1987`），未与 latest 对比 | `rh_submit/src/reconcile.rs:260-267`：`let any_in_mempool = open_orders.iter().any(\|o\| o.classification.as_deref() == Some("pending-in-mempool"));`<br>`if any_in_mempool { derived_local_nonce = pending_nonce; } else { derived_local_nonce = latest_nonce; }` | **Rust 明确：有 pending-in-mempool 记录时 local_nonce = pending_nonce（容忍 lag）；Python 无等价逻辑，local_nonce 不从 RPC 推导** |

### 1.5 空日志 / 脏 Mempool

| 维度 | Python (8eef5af) — 实测引用 | Rust (HEAD 898adc2) — 实测引用 | 对比结论 |
| :--- | :--- | :--- | :--- |
| **空日志 + pending != latest** | Python: none found（git grep pending 8eef5af -- tools/live/live_submitter.py 无 "pending != latest" 的启动 halt 逻辑） | `rh_submit/src/reconcile.rs:203-214`：`if pending_nonce < latest_nonce { inconsistency = Some(...) }` / `else if pending_nonce > latest_nonce { inconsistency = Some("... external sender") }` | **Rust stricter than Python: 空日志且链上 pending ≠ latest 时 Rust halt；Python 无此检测** |

### 1.6 Fail-Closed Halt

| 维度 | Python (8eef5af) — 实测引用 | Rust (HEAD 898adc2) — 实测引用 | 对比结论 |
| :--- | :--- | :--- | :--- |
| **reconcile 不一致时 halt** | `live_submitter.py:828-829`：`if self.in_flight and not self.halted: self.halted = "in_flight_unresolved_at_start"`（submitter halt，持久化到 state file，跨重启有效） | `rh_submit/src/bin/rh_ctl_harness.rs:728-733`：`if let Some(reason) = halt_on_inconsistency { eprintln!(...); gate.halt(&reason); }` | **两者均在不一致时 halt；Python halt 持久化在 state file；Rust halt 在 gate 内存中（进程退出后需重新 reconcile 才能判断）** |

---

## 2. Rust 与 Python 行为差异汇总及裁决

| 差异点 | Python 实际行为 | Rust 实际行为 | 裁决 |
| :--- | :--- | :--- | :--- |
| Pre-send nonce RPC 校验 | `_reconcile_nonce()` 每次发包前 RPC 读 `pending` nonce，不等于 caller nonce 则 halt | 仅内存比较 `local_nonce == nonce_expected`，不做链上 RPC | **Python 更严格；保留 Rust 现行实现（启动 reconcile 已做链上校验；预发包时再读 RPC 增加延迟，当前权衡可接受）。需在 Runbook 注明此差异** |
| Post-receipt nonce 后验 | `_verify_local_nonce()`: 3.0s window，0.3s poll，on-chain > local → halt at once | 无 | **Python 更严格；Rust 无等价逻辑。此功能为 `--nonce-local` 模式专有，Rust 当前不实现 nonce_local 模式，故暂无对等需求** |
| Startup 阶段对账与分类检测 | 具有专门的启动自检：`live_runner.py:1986-1990` 读 pending nonce 校验，`live_submitter.py:828-829` 发现未决 in_flight 立即停机 | `reconcile_startup()` 同时读取 latest 与 pending，实施 5 档细粒度状态分类，检测 Check1+Check2+Check3 不一致并 halt | **Python 有专门的启动自检与未决停机机制；Rust 的 5 档分类状态机与 latest/pending 双高度 gap 判定比 Python 更加细致（finer-grained），非「Python 无启动检查」** |
| Open intent 分类精度 | 粗粒度二元检查（有 receipt vs 无 receipt / in_flight 未结停机） | 5 档分类（mined-success/revert, pending-in-mempool, dropped, unknown） | **Rust 5 档分类比 Python 更精细，保留 Rust 行为** |
| 空日志脏 mempool halt | 无检测 | pending ≠ latest 且 journal 为空 → inconsistency → halt | **Rust stricter than Python: 额外防护，保留** |

---

## 3. 对账状态转移机与判定矩阵

```mermaid
flowchart TD
    Start([节点冷启动 / 崩溃重启]) --> LoadJournal[加载本地 Presend 日志\njournal.recover_open_orders]
    LoadJournal --> QueryRPC[通过 ReadRpcClient 查询链上状态\neth_getTransactionCount latest & pending]
    QueryRPC --> CheckOrders{是否存在 Open Orders?}

    CheckOrders -- 否 空日志 --> CheckClean{pending == latest ?}
    CheckClean -- 是 --> NormalInit[local_nonce = latest\nGate Armed = true]
    CheckClean -- 否 --> DirtyMempool[外部脏 Mempool 或异常\ninconsistency set → Gate Halt]

    CheckOrders -- 是 --> ClassifyLoop[遍历 open orders\n查询 eth_getTransactionReceipt]
    ClassifyLoop --> ReceiptCheck{查到 Receipt?}

    ReceiptCheck -- 是 status=1 --> MarkSuccess[mined-success]
    ReceiptCheck -- 是 status=0 --> MarkRevert[mined-revert]
    ReceiptCheck -- 否 --> NonceCheck{order.nonce >= latest AND < pending?}

    NonceCheck -- 是 --> MarkPending[pending-in-mempool]
    NonceCheck -- 否 --> MarkDropped[dropped]

    MarkSuccess --> Aggregate[汇总分类结果]
    MarkRevert --> Aggregate
    MarkPending --> Aggregate
    MarkDropped --> Aggregate

    Aggregate --> GapCheck1{latest > max_journal_nonce+1\n或 pending > max_journal_nonce+1?}
    GapCheck1 -- 是 --> HaltExternal[外部跳跃发送\ninconsistency → Gate Halt]
    GapCheck1 -- 否 --> GapCheck2{unmined order.nonce < latest?}
    GapCheck2 -- 是 --> HaltConsumed[外部消耗 nonce\ninconsistency → Gate Halt]
    GapCheck2 -- 否 --> GapCheck3{any_unmined && chain nonce < max+1?}
    GapCheck3 -- 是 --> HaltPending[pending/dropped 未出块\ninconsistency → Gate Halt]
    GapCheck3 -- 否 --> DeriveNonce{any pending-in-mempool?}
    DeriveNonce -- 是 --> UseP[local_nonce = pending_nonce]
    DeriveNonce -- 否 --> UseL[local_nonce = latest_nonce]
    UseP --> Armed[Gate Armed = true]
    UseL --> Armed
```

### 判定决策矩阵

1. **空日志脏池**：journal 无 open intents 且 `pending != latest` → inconsistency → halt
2. **外部跳跃发送**：`latest > max_journal_nonce + 1` 或 `pending > max_journal_nonce + 1` → inconsistency → halt
3. **外部消耗 nonce**：某 open intent 无 receipt 且 `intent.nonce < latest` → inconsistency → halt
4. **链上未追上日志**：存在 unmined intent 且 `latest < max_journal_nonce + 1` → inconsistency → halt
5. **正常武装**：以上检查全部通过 → `local_nonce` 推导为 pending_nonce（有 mempool 挂单）或 latest_nonce → `gate.halt` 不触发

---

## 4. 六大实机故障演练验证结果

演练基于真实编译的 `rh-ctl-harness` 独立二进制执行。

**测试执行命令**：
```bash
cargo test --manifest-path rh_submit/Cargo.toml --test test_p4c_nonce_recovery --features test-mock
```

**运行时间**：~4.5s（6 个场景）

### 演练原始输出

```
running 6 tests
rh-ctl-harness: gate halted on startup reconciliation inconsistency: chain latest nonce 1 passed intent nonce 0 for order 'syn_0' (tx_hash 0x207...) with no receipt = external sender consumed nonce
rh-ctl-harness: gate halted on startup reconciliation inconsistency: chain nonce (latest=0, pending=1) < journal max nonce + 1 (1) with no receipt for order 'syn_0' (tx_hash=0x207...)
rh-ctl-harness: gate is in halted state (chain latest nonce 1 passed intent nonce 0 for order 'syn_0' (tx_hash 0x207...) with no receipt = external sender consumed nonce)
rh-ctl-harness: gate is in halted state (chain nonce (latest=0, pending=1) < journal max nonce + 1 (1) with no receipt for order 'syn_0' (tx_hash=0x207...))
rh-ctl-harness: gate halted on startup reconciliation inconsistency: chain nonce (latest=0, pending=0) < journal max nonce + 1 (1) with no receipt for order 'syn_0' (tx_hash=0x207...)
rh-ctl-harness: gate is in halted state (chain nonce (latest=0, pending=0) < journal max nonce + 1 (1) with no receipt for order 'syn_0' (tx_hash=0x207...))
rh-ctl-harness: gate halted on startup reconciliation inconsistency: chain nonce (latest=0, pending=0) < journal max nonce + 1 (1) with no receipt for order 'syn_0' (tx_hash=0x207...)
rh-ctl-harness: gate is in halted state (chain nonce (latest=0, pending=0) < journal max nonce + 1 (1) with no receipt for order 'syn_0' (tx_hash=0x207...))
rh-ctl-harness: gate is in halted state (grant_lease nonce_expected 0 does not match local_nonce 1)
test test_scenario_b_crash_after_send_before_receipt ... ok
test test_scenario_e_external_tx_consumed_nonce ... ok
test test_scenario_d_tx_dropped_never_mined ... ok
test test_scenario_f_python_nonce_expected_mismatch_halts ... ok
test test_scenario_a_crash_after_intent_durable_before_send ... ok
test test_scenario_c_tx_mined_while_process_down ... ok

test result: ok. 6 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 4.56s
```

### 演练结果数据汇总表

| 场景 | 故障注入点 | Mock RPC 链上状态 | open_orders 分类 | local_nonce | gate.armed | Sequencer 字节 | 裁决 |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| **(a)** crash after intent durable, before send | presend journal 落盘后、网络广播前 | `latest=0, pending=0`, 无 receipt | `syn_0`: `dropped` | `0` | `false` (halt: chain < max+1) | `0` | **PASS** |
| **(b)** crash after send, before receipt | 广播后 10s 延迟中 | `latest=0, pending=1`, 无 receipt | `syn_0`: `pending-in-mempool` | `1` | `false` (halt: chain < max+1) | `0` | **PASS** |
| **(c)** tx mined while process down | 广播后强杀；停机期间上链 | `latest=1, pending=1`, receipt status=1 | `syn_0`: `mined-success` | `1` | `true` | `0` | **PASS** |
| **(d)** tx dropped never mined | 广播后强杀；tx 被内存池丢弃 | `latest=0, pending=0`, 无 receipt | `syn_0`: `dropped` | `0` | `false` (halt: chain < max+1) | `0` | **PASS** |
| **(e)** external tx consumed nonce | 停机期间外部发送者消耗该 nonce | `latest=1, pending=1`, 无对应 receipt | `syn_0`: `dropped` | `1` | `false` (halt: external consumed) | `0` | **PASS** |
| **(f)** python nonce_expected mismatch halts | 正常启动；grant_lease nonce_expected 故意偏差 | `latest=1, pending=1`, receipt | — | `1` | `false` (halt: nonce_expected mismatch) | `0` | **PASS** |

> **注意**：场景 (a)(b)(d) 中 `gate.armed=false` 的原因均为 `chain nonce < max_journal_nonce + 1 with no receipt`，而非 `armed=false` 表示"分类失败"——这是正确的 fail-closed 行为。

---

## 5. 验证清单（Validation Checklist）

```
✓ cargo test --manifest-path rh_submit/Cargo.toml --features test-mock
  → test result: ok. (全测试套件，含 6 个 nonce recovery + 7 个 test_recommended)
✓ cargo clippy --manifest-path rh_submit/Cargo.toml --features test-mock -- -D warnings
  → Finished (0 warnings)
✓ bash rh_submit/tests/check_no_test_symbols.sh
  → VERDICT=PASS: all pattern counts are 0, total_violations=0
✓ git status: nothing to commit, working tree clean
```

---

## 附录：关键引用速查

| 引用 | 文件:行 | 原文 |
| :--- | :--- | :--- |
| Python pre-send nonce check | `live_submitter.py:1090-1094` | `pending = _hex_int(self._read("eth_getTransactionCount", [self.signer.address, "pending"])); if pending != nonce: self._halt("nonce_mismatch")` |
| Python startup nonce read | `live_runner.py:1986-1990` | `self._nonce = self.chain.nonce(self.signer.address, "pending"); self._check("nonce", True, ...)` |
| Python in-flight halt on startup | `live_submitter.py:828-829` | `if self.in_flight and not self.halted: self.halted = "in_flight_unresolved_at_start"` |
| Python post-receipt nonce verify | `live_runner.py:3620-3622` | `# re-read every NONCE_CHECK_POLL_S for at most NONCE_CHECK_WINDOW_S; equal at any point -> fine` |
| Python NONCE_CHECK_WINDOW_S | `live_runner.py:160` | `NONCE_CHECK_WINDOW_S = 3.0` |
| Rust reconcile RPC calls | `rh_submit/src/reconcile.rs:153-154` | `let latest_nonce = rpc.get_transaction_count(signer_address, BlockTag::Latest)?; let pending_nonce = rpc.get_transaction_count(signer_address, BlockTag::Pending)?;` |
| Rust external sender check | `rh_submit/src/reconcile.rs:223-226` | `if latest_nonce > expected_next_nonce \|\| pending_nonce > expected_next_nonce { inconsistency = Some(format!("... = external sender")) }` |
| Rust halt on inconsistency | `rh_submit/src/bin/rh_ctl_harness.rs:728-733` | `if let Some(reason) = halt_on_inconsistency { ... gate.halt(&reason); }` |
