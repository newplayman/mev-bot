# R3-RUST-TEST：FIX3 Rust 部分（R3-1…R3-7）测试与构建证据（2026-10-19，二级执行器自测；一级请自行复算）

## 0 结论
- 编译 0 error；warning 数与 FIX2 逐 crate 相同（`rh_preexec` lib 10、`g2-live-shadow` 25）。`--locked --offline` 通过，`Cargo.toml`/`Cargo.lock` 未变。
- `--lib --bins`：**240 过 / 2 败 / 2 忽略**（共 244）。2 个失败正是允许的旧失败 `g2_contract::t535_*`，没有别的失败。`--lib g2_sender` **67/67**，连跑 5 次都是 67/67。`--test source_scan` **2/2**。
- 交叉测试：Rust 写出扩展账本，b2 `ArbExtensionLedger.load()` 严格重放 **PASS**（`next_nonce` 320 → 321）；Python `CrossRustFixtureTests` PASSED；Python 全套 104 过 / 1 跳过 / 0 败。
- 影子模式 256 块（预算 1,000,000 µs）：FIX2 冻结树 vs FIX3 树各跑 2 次，**256/256 决策逐块相同，5/5 would-send calldata 全文 sha256 相同**，`projection_sha256` 两边都是 `5f889c29…90fd`（与 R2-VERIFY-3 相同）；事件行里没有任何 `sender` 键。
- R3-1 实机：`--check-sender-config` 在 strace 下 OK / FAIL 共 4 次，网络类系统调用 0、flock 0、写打开 0、文件系统改动 0、钥文件 open 0。端到端 A/B（同一个坏配置）：FIX2 先连 2 次（本机假监听器）、flock 10 次、建了工作目录才拒；FIX3 的 socket / connect / bind / flock / mkdir 全是 0，工作目录不存在。
- 变异 18/18 全部变红，源码逐字节恢复。
- aarch64 冻结件 `staging-r3/frozen/g2-live-shadow`：sha256 **`5e7d57152d6acf0265077a749ef7f69f84a97fdd466a1c5b7fc59ead95c46973`**，**7,944,808 字节**，静态链接、已 strip；两个空目录各重编一次，逐字节相同。

## 1 源码与环境
- 改动的 3 个文件（Mac W3 与 amd-mi50 `/data2/t1p-r3-fix3/worktree` 一致）：
  - `src/g2_sender.rs` `357f05844389d8ae278eb698ff74f3512af234c9bd350dc339826d81884990ec`
  - `src/g2_stage_a_runtime.rs` `143b958aa96af35333199e0c86115a089fadb2a4616bd752ccad961e9964887d`
  - `src/bin/g2_live_shadow.rs` `aba33fb859e23533758f0baa47b3255feba96ad3ae5312b88659da72e6019bcb`
- 对 `BASE-FIX2-MANIFEST.sha256` 的 262 个 `worktree/` 条目逐一 `shasum -c`：只有上面 3 个 FAILED；`find worktree` 与清单比，没有新增或缺失的文件。
- amd-mi50：只用 `/data2/t1p-r3-fix3/`。`target` 从 `/data2/t1o-r2-exec-rust-fix2/target` 只读复制（`cp -a`）；基线树 `base-fix2/worktree` 与 `target-base` 从 `/data2/t1o-r2-verify-3/` 只读复制（`target-base/release/g2-live-shadow` sha `15595036…e556` = R2-VERIFY-3 记录的 FIX2 x86 二进制）；`inputs/`、`tools-orig/`（原 `t2_equiv.py`/`strict_cmp.py`/`xcheck2.py`）同样只读复制。
- Python：W3 `python/` 只读快照（rsync，未改 W3）；关键文件 sha 与一级终版 ACCEPT 一致：`g2_reconcile.py` `a7d5ef90…2481`、`tests/test_g2_reconcile.py` `c00c01af…8330`、`g2_common.py` `04bc0117…ade28`、`g2_lease_issuer.py` `055a82f2…53ecd`。
- 网络：只有影子回放经 HTTP 读 amd-mi50 本机 `127.0.0.1:8547`（与 R2-VERIFY-3 同口径，没开 8548/9642）；端到端用的 9642/8548/8547 全是 `127.0.0.1` 上自己起的假监听器（`tools/listen3.py`，只 accept 后立刻关）。没连实盘机、节点机或任何公网端点。

## 2 编译（最终源码）
`bash tools/run_tests.sh $R/worktree $R/target logs/build-final.log build --release --locked --offline -j12 --lib --bins` → exit 0，0 error。warning：`rh_preexec (lib) 10`、`g2-live-shadow 25`，其余 crate 与 FIX2（R2-VERIFY-3 `build-1.log`）逐行相同。x86 产物（仅记录）：`target/release/g2-live-shadow` sha `5f7e9c82…4d40`，12,846,448 字节。

## 3 测试（`T249_TMP_ROOT=<新建 0700 空目录>`，`--release --locked --offline -j12`）
| 范围 | 结果 | FIX2（R2-VERIFY-3） |
|---|---|---|
| `--lib --bins --no-fail-fast` 合计 | **240 过 / 2 败 / 2 忽略** | 229 / 2 / 2 |
| 其中 lib（223） | 221 过 / 2 败 | 211 / 2 |
| 其中 `g2_sender` | **67 / 67**（+10：`r3_1_*`×3、`r3_2_*`、`r3_3_*`、`r3_5_*`、`r3_6a_*`、`r3_6b_*`、`r3_7_*`×2）；另连跑 5 次均 67/67 | 57 / 57 |
| 其中 bin `g2_live_shadow`（14） | 12 过 / 2 忽略（+1：`r3_check_sender_config_tests::r3_1_check_sender_config_ok_and_fail_touch_nothing`；2 个忽略是 T2 重放 / 基准，随改动编译通过） | 11 / 2 忽略 |
| 其中其余 bin | 7 过 | 7 |
| `--test source_scan` | **2 / 2** | 2 / 2 |
| `--lib r5_roundtrip_fixture_for_b2_load` | 1 / 1 | 1 / 1 |

失败名单（`logs-r3/amd-mi50/new.failed.txt`，与基线逐字相同）：
- `g2_contract::t535_unsigned_record_tests::nodestate_would_send_with_wrong_path_or_no_payload_is_rejected`（`src/g2_contract.rs:414:3`）
- `g2_contract::t535_unsigned_record_tests::t551_two_t544_bound_goldens_reencode_and_writer_emit_lab_records`（`src/g2_contract.rs:316:53`）

`"eth_sendRawTransaction"` 字面量：`src/g2_sender.rs:985`（`HttpSubmit::submit_once`）、`src/g2_sender.rs:2391`（它的单测）；另 `src/g2_live.rs:527` 是原有的"拒绝方法"单测列表（source_scan allowlist 早已登记）。没有别处。

## 4 影子模式 256 块等价（不设 T2_SENDER；预算 1,000,000 µs）
窗口 `91570969-91570994,91610120-91610145,91622967-91622994,91656762-91656787,91700000-91700149`（256 块）；`tools/run_harness.sh`（R2-VERIFY-3 原件只改路径：base = FIX2 冻结树，new = FIX3 树；显式 unset T2_SENDER/T2_SLACK/T2_FOLLOW_HEADS/T2_CODE_REGISTRY）；比对用原件 `t2_equiv.py` + `strict_cmp.py`。
| 比对 | t2_equiv 相同 / 不同 | strict 决策相同 | 去遥测内容相同 | would-send | calldata |
|---|---|---|---|---|---|
| FIX2 a vs FIX3 a | 256 / 0 | 256 | 256 | 5 vs 5 | 全相同 |
| FIX2 b vs FIX3 b | 256 / 0 | 256 | 256 | 5 vs 5 | 全相同 |
| FIX3 a vs FIX3 b | — | 256 | 256 | — | 全相同 |
| FIX2 a vs FIX2 b | — | 256 | 256 | — | 全相同 |
| R2-VERIFY-3 的 FIX2 运行 a（只读）vs FIX3 a | 256 / 0 | — | — | 5 vs 5 | — |
- `projection_sha256` 各组两边都是 `5f889c2949088a17159bb0fa2e8a9dc6594de6f1c5a664231649412ea8b890fd`；outcome：FAIL_CLOSED_PRE_SIGN 247 / UNKNOWN 4 / WOULD_SEND 5。
- 5 个 would-send 的 calldata 全文 sha256（由 `calldata_hex` 自算，两次 FIX3 运行一致，与 R2-VERIFY-3 记录相同）：91610140 `550dee1c…2674`、91610141 `53150085…9da4`、91622987 `1292815f…0079`、91622989 `7c9b9bf3…5c7f`、91656782 `ca545cbc…bcd08`。
- FIX3 事件行里 `sender` 类键 0 个。整行逐字节相同 0/256，差异只在遥测键（`t_wall` 256、`sim_batch_items_t2`、`batch_items`/`universe_refresh` 各 1），与 FIX2 自比相同。

## 5 交叉测试与 b2 重放
- genesis 夹具 `worktree/rh_preexec/tests/fixtures/ext-ledger-genesis.jsonl` sha `73dda1c2…07261`（与清单一致）。旧 roundtrip 文件先挪开，再单跑 `cargo test --lib r5_roundtrip_fixture_for_b2_load` → 1 过；生成账本 6 行 `import、reserve、signed、submit_started、submitted、settled`（文件 sha 含 pid / 时间，每次不同，本次 `86d8526f…6f80`）。
- `tools/xcheck2.py`（R2-VERIFY-3 原件只改路径；临时目录副本，只读）：`load` 成功，`pending={}`、`stopped=False`、`unknown=False`；**`next_nonce` 320 → 321**；`cumulative_spent_wei` 70810646466000 → 76810646466000（增量 6e12 = settled.actual_fee_wei）；settled profit 5e16、net 49994000000000000、confirmations 21、status 1；reserve.max_cost_wei 10400000000000。
- Python（amd-mi50 3.12，`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -rs -p no:cacheprovider`）：`CrossRustFixtureTests` **1 passed**；全套 **104 passed, 1 skipped, 153 subtests passed**，跳过的是需要 Mac 上 b2 staging 包的 `test_r2_tools.py:186`（与 R2-VERIFY-3 相同原因）。Python 侧读 Rust 源码的检查（`SenderConfig` 结构、`cfg.intents_dir.clone()`、`.budget_sock_path`、Lease 字段）都通过。

## 6 R3-1 实机证据（amd-mi50，最终二进制）
夹具：bin 单测设 `R3_CHECK_FIXTURE_OUT` 生成的完整合成配置（43 池 / 9 资产 / 3 实现 / 合成 genesis / "不是钥"的占位钥文件）。

**`--check-sender-config` × strace**（`tools/strace_check.sh`；`strace -f -e trace=%network,%file,flock,write`）：
| 用例 | exit | 网络类系统调用 | flock | 写打开 | 文件系统改动 | 钥文件 open | 钥文件 lstat | 非 fd1 写 |
|---|---|---|---|---|---|---|---|---|
| OK readonly | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| OK submit | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| FAIL `CONFIG_APPROVED_POOLS_SHA_MISMATCH` | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| FAIL `sender_config_parse:unknown field` | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

夹具目录前后 `find` 的路径 / 大小 / mode / mtime 完全相同；`--work-dir`、`--ledger-dir` 没被创建。OK 输出示例开头：`{"sender_config_check":"OK","config_path":…,"readonly":true,"submit":false,"config_sha256":"19f2db91…","binary_sha256":…,"signer_file":"untouched_readonly"…}`。

**端到端 A/B**（`tools/e2e_r3_1.sh`：`--mode sender --sender-readonly`，真实 universe 输入，relay / node ws / rpc 全指向本机假监听器，`strace -f -e trace=socket,connect,bind,flock,mkdir,mkdirat`）：
| 用例 | exit | inet connect | socket() | bind | flock | mkdir | 假监听器收到连接 | 建了工作目录 |
|---|---|---|---|---|---|---|---|---|
| FIX2 + 坏配置（多一个字段） | 1 | 2 | 4 | 2 | 10 | 7 | 2 | 是 |
| **FIX3 + 同一坏配置** | 1 | **0** | **0** | **0** | **0** | **0** | **0** | **否** |
| FIX2 + `..` 路径配置 | 0（照常启动） | 40 | 44 | 3 | 24 | 9 | 40 | 是 |
| **FIX3 + `..` 路径配置** | 1（`CONFIG_PATH_PARENT_COMPONENT:python_root`） | **0** | **0** | **0** | **0** | **0** | **0** | **否** |
| FIX3 + 好配置 | 0（正常启动） | 40 | 44 | 3 | 24 | 9 | 40 | 是 |

FIX3 好配置运行的 `sender_started` 行：`…"config_sha256":"5f9744da…","probe_path":".../run/nodestate/sender/readonly-tail-probe.bin","probe_fs_dev":66304,"ledger_fs_dev":66304,"probe_same_fs":true}`；`summary.json` 与 `rollup.jsonl` 末行都有 `sender_idle`，stderr 有 `sender_idle_final`（R3-6b 的输出路径实跑可见）。

## 7 aarch64 冻结件（Mac）
- 配方：`build-aarch64-r3.sh`（照 `wt-liq-t1n-shadow-fix-20261018/build-fix.sh`：`RUSTC_BOOTSTRAP=1`、`CARGO_HOME`/zig 链接器/cc/ar 用 `g2-live-aarch64-build-v31-universe-20261016T0355Z/` 原件、`CARGO_PROFILE_RELEASE_PANIC=abort`、`CARGO_NET_OFFLINE=true`、`cargo -Z build-std=std,panic_abort build --release --locked --offline -j2 --target aarch64-unknown-linux-musl --bin g2-live-shadow`、`nice -n 10`）；只改 `CARGO_TARGET_DIR` 与 `TMPDIR`（`W3/tmp-aarch64`）。rustc 1.93.0（Homebrew）。
- 第 1 次：空目录 `W3/target-aarch64` → `Finished … in 1m 47s`，exit 0（`logs-r3/build-aarch64-1.log`）。
- 第 2 次：另一个空目录（会话 scratchpad `target-aarch64-clean4`）→ `Finished … in 1m 43s`，exit 0（`logs-r3/build-aarch64-2.log`）。
- 两份产物：都是 7,944,808 字节、sha256 `5e7d57152d6acf0265077a749ef7f69f84a97fdd466a1c5b7fc59ead95c46973`，`cmp` 无差异。两次构建前后源码 sha 相同（`logs-r3/src-before-build1.sha256` = `logs-r3/src-after-build2.sha256`）。
- 冻结：`staging-r3/frozen/g2-live-shadow`（从第 1 次产物 `cp -p`）+ `g2-live-shadow.sha256`；`file`：`ELF 64-bit LSB executable, ARM aarch64, version 1 (SYSV), statically linked, stripped`。没有运行它，也没拷到任何机器。
- 对比 FIX2 冻结件（`edf801d2…`，7,917,352 字节）：+27,456 字节。R3-7 之前那一版（`74e19d9f…`，7,937,320 字节）已作废，移到 `logs-r3/superseded-74e19d9f/`。

## 8 变异（详表见 `CHANGES-R3-FIX3-RUST.md` §2）
`/data2/t1p-r3-fix3/mut4/`（最终源码的独立副本 + target），`tools/mutate3.py`：18 个变异（R3-1×7、R3-2、R3-3、R3-5、R3-6b×3、R3-7×5，其中 R3-7-d 是故意改"判定"），每个只跑对应单测 → **18/18 KILLED**；结束时三份源文件 sha 与开始相同（`restored=True`）。

## 9 amd-mi50 命令（`R=/data2/t1p-r3-fix3`；脚本副本在 `logs-r3/amd-mi50-tools/`，日志副本在 `logs-r3/amd-mi50/`）
```
# 一键：编译 → lib+bins → g2_sender×5 → source_scan → roundtrip+xcheck2+Python → 影子 256 块×4 → strace → 端到端 A/B
bash $R/tools/final_validate.sh            # 进度: $R/logs/final.progress
# 其中各步（tools/run_tests.sh 只是设 PATH/CARGO_TARGET_DIR/CARGO_NET_OFFLINE 后在包目录里 nice -n 10 cargo "$@"）:
bash tools/run_tests.sh $R/worktree $R/target logs/build-final.log build --release --locked --offline -j12 --lib --bins
T249_TMP_ROOT=<0700 空目录> bash tools/run_tests.sh $R/worktree $R/target logs/test-lib-bins-final.log test --release --locked --offline -j12 --no-fail-fast --lib --bins
T249_TMP_ROOT=<0700 空目录> bash tools/run_tests.sh $R/worktree $R/target logs/test-g2_sender-rep$i.log test --release --locked --offline -j12 --lib g2_sender   # i=1..5
bash tools/run_tests.sh $R/worktree $R/target logs/test-source_scan-final.log test --release --locked --offline -j12 --test source_scan
T249_TMP_ROOT=<..> bash tools/run_tests.sh $R/worktree $R/target logs/test-roundtrip.log test --release --locked --offline -j12 --lib r5_roundtrip_fixture_for_b2_load
PYTHONDONTWRITEBYTECODE=1 python3 $R/tools/xcheck2.py
(cd $R/python && PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -rs -p no:cacheprovider tests)
bash $R/tools/run_eq4.sh                   # base a / new a / base b / new b + t2_equiv / strict_cmp
bash $R/tools/strace_check.sh              # --check-sender-config × strace（夹具: e2e/fixture2）
bash $R/tools/e2e_r3_1.sh                  # FIX2 vs FIX3 端到端（本机假监听器 19642/18548/18547）
python3 $R/tools/mutate3.py $R/mut4        # 变异（在独立副本里）
# 生成 --check-sender-config 夹具（一级复算用；目录必须不存在）:
R3_CHECK_FIXTURE_OUT=<新目录> bash tools/run_tests.sh $R/worktree $R/target logs/x.log test --release --locked --offline -j12 --bin g2-live-shadow r3_check_sender_config_tests -- --exact r3_check_sender_config_tests::r3_1_check_sender_config_ok_and_fail_touch_nothing --nocapture
# 手工检查（坏配置应 exit 3、一行 FAIL JSON；--work-dir 等必填参数要写但不会被创建）:
$R/target/release/g2-live-shadow --check-sender-config --mode sender --sender-config <cfg.json> --sender-readonly --work-dir /x/run --allowed-root /x --ledger-dir /x/l --v2-fees /x/v --universe /x/u
```

## 10 局限
1. 发送端只在单测 / 本机假端点下跑过：没有真实节点上的 `--sender-readonly` / `--sender-submit` 实跑（按约束不连实盘机 / 节点机），R3-7 的 `preflight_heads` / `reject_detail` 只用 FakeNode 与原始 JSON 假 RPC 验证过。
2. 影子等价只在 1,000,000 µs 预算下判定（3200 µs 线上预算下重放本身不稳定，与 R2-VERIFY-3 相同）。
3. aarch64 二进制只证明能编出来、可复现、是静态 ELF；没有上机运行。
4. `--check-sender-config` 的 OK 路径用的是合成配置；没有用真实 readonly 配置跑（那份配置里的路径在实盘机上）。
