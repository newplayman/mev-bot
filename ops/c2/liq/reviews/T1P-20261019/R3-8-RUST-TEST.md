# R3-8-RUST-TEST：nodestate 候选改用头 N 自己的 baseFee（2026-10-19，二级执行器自测；一级请自行复算）

基线是 FIX3（已 ACCEPT，`staging-r3/frozen/` 里的 `5e7d5715…` 没有动）。

**两轮说明**：第 1 轮（日志在 `logs-r3-8/amd-mi50/`）跑完后，我发现插入新函数时把 `ns_decide` 原来的 `///` 文档注释挤到了新函数上方，于是把它挪回原位（只改注释位置，`g2_live_shadow.rs` 由 `6a2f730b…` 变成 `ab0043e1…`）。随后用**最终源码**把全部验证重跑了一遍（第 2 轮，日志在 `logs-r3-8/amd-mi50/v2/`，回放输出名前缀 `v2-`）。两轮的 x86 二进制相同（`c89ed18c…5984`），aarch64 也相同（`f735f890…`，见 §5）。下文数字以第 2 轮为准，两轮结论一致。amd-mi50 只用新目录 `/data2/t1p-r3-8/`：`target`、`target-base`、`inputs`、`tools-orig` 从 `/data2/t1p-r3-fix3/` 只读复制，FIX3 树复制成 `base-fix3/worktree`。没有删除任何东西，只新建目录。日志副本在 `logs-r3-8/amd-mi50/`，脚本在 `logs-r3-8/amd-mi50-tools/`。

## 0 结论
- 编译 0 error，warning 数与 FIX3 相同（lib 10、g2-live-shadow 25）。`--lib --bins`：**242 过 / 2 败 / 2 忽略**（两轮相同），2 个失败仍只是允许的 `g2_contract::t535_*`。`g2_sender` **68/68**，连跑 5 次都是 68/68。`source_scan` **2/2**。
- 影子 256 块，FIX3 vs R3-8（不设任何旋钮）各跑 2 次：**引擎决策逐块相同，5/5 calldata 相同**，`projection_sha256` 都是 `5f889c29…90fd`。唯一例外是第 2 轮 R3-8 的 b 次运行，块 91656771 的 UNKNOWN 原因标签不同；这是诊断路径上一个原有的 3 ms 墙钟截止造成的，与 baseFee 无关，同一二进制重跑后消失，见 §3(e)。去掉新增的 `basefee_source` 键后，内容（去遥测）也是 256/256 相同。原因是回放 harness 每个头都把"轮询值"设成该头自己的 baseFee，两种来源在回放里取值相同。
- 实盘的偏差在回放里复现了：harness 加 `T2_POLLED_BASEFEE_SKEW=88000`，让轮询值比头的 baseFee 高 88000 wei（实盘例子是 20088000 vs 20000000）。
  - FIX3 sender：进到节点检查的 3 个候选全部被 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` / `BASE_FEE_MISMATCH` 拒，候选 baseFee = 头 + 88000。这就是实盘看到的现象。
  - R3-8 sender：5/5 的 `candidate_base_fee` 都等于头的 baseFee；那 3 个候选过了头一致性检查，走到下一道闸（回放特有的 nonce 闸，见 §3）。
  - R3-8 影子模式加偏移：与不加偏移逐块相同（256/256），证明引擎已经不再用轮询值。
- 头缺 baseFee（`T2_DROP_HEAD_BASEFEE=1`）：
  - sender 模式：所有有效头（252 个）都是 `NODESTATE_UNKNOWN` / `head_basefee_missing`，0 次进 sender；另外 4 个是原有的 `newheads_discontinuity_gap`。
  - 影子模式：回退到轮询值（`basefee_source=health_poll`），决策 256/256 不变。
- 交叉测试 PASS（b2 `load()` 重放 `next_nonce` 320→321，Python Cross PASSED，全套 104 过 / 1 跳过）。`--check-sender-config` 的 strace 结论与 FIX3 相同（全 0）。变异 21/21 变红（FIX3 的 18 个 + R3-8 新增 3 个）。
- aarch64：`staging-r3/frozen-r3-8/g2-live-shadow`，sha256 **`f735f8908c3d4710e4e26ca2bf66cb29060c3a9eddf494b0b2f5cb38167a1b67`**，**7,945,192 字节**，静态链接、已 strip；两个新空目录各重编一次，逐字节相同。

## 1 源码
| 文件 | FIX3 | R3-8 |
|---|---|---|
| `src/g2_sender.rs` | `357f0584…90ec` | **`21f25e8eba74f1745368a6a81190b52443fa082e387892dd7689541e2e3f799c`** |
| `src/bin/g2_live_shadow.rs` | `aba33fb8…19bcb` | **`ab0043e13d7a2aad60b2f83df2e7b2476031cf55ad124f2cd54215cfafc2bbe6`**（最终；第 1 轮是 `6a2f730b…`，区别只在一行文档注释的位置） |
| `src/bin/g2_live_shadow_t2/replay.rs`（`#[ignore]` 的测试 harness，不进生产二进制） | `e5fd0f8e…3f75` | **`de518de96dc6b82a23ef25d4d5f21c44db4335f68ebb636fcf9ed12c57c726b0`** |
| `src/g2_stage_a_runtime.rs` | `143b958a…887d` | 未变 |

对 BASE 清单的 262 个 worktree 文件：只有上面 4 个不同（`replay.rs` 是这轮新加入改动列表的），没有新增 / 缺失。`Cargo.toml`/`Cargo.lock` 未变。`"eth_sendRawTransaction"` 仍只在 S:985 与 S:2391（外加 `g2_live.rs:527` 原有的拒绝列表单测）。Python 快照关键 sha 与一级终版相同（`g2_reconcile.py` `a7d5ef90…`、`tests/test_g2_reconcile.py` `c00c01af…`）。

## 2 测试（`/data2/t1p-r3-8`，`--release --locked --offline -j12`，`T249_TMP_ROOT` 为新建的 0700 空目录）
| 范围 | R3-8 | FIX3 |
|---|---|---|
| `--lib --bins` | **242 过 / 2 败 / 2 忽略** | 240 / 2 / 2 |
| 其中 lib | 222 过 / 2 败（+1：`g2_sender::tests::r3_8_report_carries_candidate_base_fee`） | 221 / 2 |
| 其中 bin `g2_live_shadow` | 13 过 / 2 忽略（+1：`r3_8_head_basefee_tests::r3_8_nodestate_candidate_basefee_is_the_heads_own`） | 12 / 2 |
| 其余 bin | 7 过 | 7 |
| `--lib g2_sender` ×5 | 68/68 ×5 | 67/67 |
| `--test source_scan` | 2/2 | 2/2 |
| roundtrip + b2 重放 | 1/1；`load` OK、`next_nonce` 320→321、`cumulative_spent` +6e12 | 同 |
| Python | Cross 1 passed；全套 104 passed / 1 skipped（Mac 路径那条） | 同 |

## 3 影子 / sender 回放（窗口同 R2-VERIFY-3，256 块，预算 1,000,000 µs，只经 HTTP 读本机 127.0.0.1:8547）
脚本 `tools/run_harness_r38.sh`：只允许 5 个旋钮 `T2_POLLED_BASEFEE_SKEW`、`T2_DROP_HEAD_BASEFEE`、`T2_SENDER`、`T2_CODE_REGISTRY`、`T2_SLACK`，其余一律拒绝。三棵树：`base` = FIX3；`baseh` = FIX3 只把 `replay.rs` 换成 R3-8 版（让 FIX3 引擎也能接这些旋钮，引擎代码一字未动）；`new` = R3-8。sender 回放是仓库原有的 sign-only 一次性账本 + 钉住节点 latest，什么都不提交。分析脚本 `tools/analyze_r38.py`，汇总在 `r38-analysis-summary.json`。

**(a) 等价（不设旋钮）**
| 比对 | t2_equiv 相同/不同 | strict 决策相同 | 去 `basefee_source` 后内容相同 | would-send / calldata |
|---|---|---|---|---|
| FIX3 a vs R3-8 a | 256 / 0 | 256 | 256 | 5 vs 5，全相同 |
| FIX3 b vs R3-8 b | 256 / 0 | 256 | 256 | 5 vs 5，全相同 |
| R3-8 a vs b、FIX3 a vs b | — | 256 | 256 | — |

R3-8 的事件行：`basefee_source=head` 252 行；另 4 行在选 baseFee 之前就因 `newheads_discontinuity_gap` 返回了 UNKNOWN，没有这个键。FIX3 的行里没有这个键。整行逐字节差异只来自这一个新键和原有的遥测键。**没有任何决策差异。**

**(b) 偏移旋钮：轮询值 = 头 + 88000 wei**
| 运行 | 结果 |
|---|---|
| R3-8 影子 vs R3-8 影子（无偏移） | t2_equiv 256/0，strict 决策 256 相同，内容 256 相同（`projection_sha256` 不变） → 引擎用的是头的 baseFee |
| FIX3 影子 vs FIX3 影子（无偏移） | 37 块决策元组变化、**0 块 outcome 变化**：32 块是 `net_not_positive_after_gas_and_margin:<净值>` 里的金额变了；5 个 would-send 仍是 would-send，但 gas_cost 和 minProfit 各多了 `gas × 88000`（例：91610140，gas 680137，gas_cost 13658511234000→13718363290000，min_profit 32045806780645→32105658836645，差都是 59,852,056,000 = 680137×88000），minProfit 编进 calldata，所以 calldata 也变了。这一组说明 FIX3 的定价确实吃的是轮询值。 |

**(c) sender 回放（`T2_SENDER=1`、`T2_SLACK=1`、R9.1 登记表 `code-registry.json` `5108abc3…`）逐个候选**
| 块 | 头 baseFee | FIX3 + 偏移：候选 baseFee / 结果 | R3-8 + 偏移：`candidate_base_fee` / 结果 | R3-8 无偏移 |
|---|---|---|---|---|
| 91610140 | 20082000 | 20170000 / `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` (`BASE_FEE_MISMATCH`) | 20082000 / `NONCE_LATEST_PENDING_LEDGER_MISMATCH` | 20082000 / 同左 |
| 91610141 | 20000000 | 20088000 / 同上 `BASE_FEE_MISMATCH` | 20000000 / `NONCE_…` | 同 |
| 91622987 | 20216000 | —（`ROUTE_POOL_QUALIFICATION_MISMATCH`，在节点检查之前） | 20216000 / `ROUTE_POOL_QUALIFICATION_MISMATCH` | 同 |
| 91622989 | 20320000 | —（同上） | 20320000 / 同上 | 同 |
| 91656782 | 20020000 | 20108000 / `BASE_FEE_MISMATCH` | 20020000 / `NONCE_…` | 同 |

- 进了节点检查的 3 个候选：FIX3 全部死在头一致性检查，R3-8 全部过了，走到下一道闸。`NONCE_LATEST_PENDING_LEDGER_MISMATCH:latest=72:pending=72:ledger=0` 是回放特有的：一次性账本 genesis 的 next_nonce=0，节点读到的是真实 EOA 的 nonce。它在头检查**之后**，与本修复无关，实盘不会出现。另外 2 个路线池不在 R9.1 的 43 池登记表里，在节点检查之前就被拒了，两版相同。
- FIX3 的报告还没有 `candidate_base_fee` 字段，表里的 FIX3 候选 baseFee 取自 R3-7 的 `preflight_heads.candidate.base_fee`。
- （第一轮 sender 回放没设 `T2_SLACK`，harness 默认 slack=8，5 个候选全在 `INTENT_MAX_BLOCK_NOT_N_PLUS_ONE` 被拒、没走到节点检查；那时 R3-8 报告的 `candidate_base_fee` 也已经 5/5 等于头。上表是 `T2_SLACK=1` 的结果。）

**(d) 头缺 baseFee（`T2_DROP_HEAD_BASEFEE=1`；钉住的节点 latest 仍是真值）**
| 运行 | 结果 |
|---|---|
| R3-8 sender | 252 行 `NODESTATE_UNKNOWN` / `head_basefee_missing` + 4 行原有的 `newheads_discontinuity_gap`；**sender 报告 0 份**（一个候选都没进 sender） |
| R3-8 影子 | 回退到轮询值：`basefee_source=health_poll` 252 行；strict 决策 256/256 与正常运行相同。t2_equiv 报"不同 256"、内容比对 0 相同，唯一原因是 harness 把 `head_basefee` 置空了，它本身在 t2_equiv 的投影字段里；`differing_top_keys` 只有 `head_basefee` 和遥测键 |

**(e) 第 2 轮唯一的差异：块 91656771（与 baseFee 无关）**
- 第 2 轮 FIX3 b vs R3-8 b：t2_equiv 255/1，strict 决策 255。差异只在块 91656771：两边 outcome 都是 `NODESTATE_FAIL_CLOSED_PRE_SIGN`、`candidates_found=0`、`cycles_quoted=446`；但 R3-8 b 的原因是 `discovery_unknown:no_cycle_through_touched_pools`，另一边是 `discovery_unknown:state_range_incomplete`（`unknown_breakdown`：`{no_cycle_through_touched_pools:1}` vs `{STATE_RANGE_INCOMPLETE:10, quoted_not_profitable:22}`）。
- 原因：这个原因标签来自 `src/g2_universe.rs:535-545`（截止在 L539） 的 `diagnose_quotes`。它只在"没有候选"的路径上跑，并用 `Instant::now() + 3 ms` 的**墙钟截止**重新枚举环；机器忙时 3 ms 内一个环都没枚举到，就记成 `no_cycle_through_touched_pools`。这段代码 FIX3 与 R3-8 完全相同，本轮没碰；它也不读 baseFee（找环 / 报价在 gas 计价之前）。回放里这个块的头 baseFee（20046000）和轮询值本来就相同。
- 证据：同一 R3-8 二进制自己比（v2 new a vs new b）也在同一块出现同样的差异；全部 25 组回放里只有这 1 次是 `no_cycle_…`，其余 24 次都是 `state_range_incomplete`；当时 amd-mi50 的 load 约 11.6（平时约 5）；用同一二进制重跑 b（`v3-eq-new-1s-b`，load 7.7）对 FIX3 b：t2_equiv **256/0**、strict 决策 **256**、5/5 calldata 相同（`logs-r3-8/amd-mi50/v2/v3-*`）。
- 结论：不是本轮改动造成的决策差异。这个 3 ms 截止让诊断原因标签在负载高时不稳定，是原有问题，建议另立项（例如改成按环数而不是按墙钟截止）。

## 4 变异（第 2 轮：`/data2/t1p-r3-8/mut-214428/`，最终源码的独立副本；第 1 轮 `mut-212106/` 结果相同；`tools/mutate3.py`）
21 个全部 KILLED，结束时源文件 sha 恢复（`restored=True`，起始 sha 即最终源码 `21f25e8e…` / `143b958a…` / `ab0043e1…`）。新增 3 个：
| 编号 | 改掉的东西 | 单测 | 结果 |
|---|---|---|---|
| R3-8-a-fallback | sender 模式缺头 baseFee 时不再 fail-closed（落到轮询值） | bin `r3_8_nodestate_candidate_basefee_is_the_heads_own` | 变红 |
| R3-8-b-poll-first | 有头 baseFee 时仍用轮询值（= FIX3 的行为） | 同上 | 变红 |
| R3-8-c-report | 报告去掉 `candidate_base_fee` | `g2_sender::tests::r3_8_report_carries_candidate_base_fee` | 变红 |

`ns_decide` 里调用这个函数的那一行没有用单测变异（要建完整的 NsCtx）。它的正确性由 §3(b)(c) 回放证明：把它换回 FIX3 的取法，就是 `baseh` 那组的结果。

## 5 aarch64（Mac，配方同 FIX3 的 `build-aarch64-r3.sh`；全部用**新建空目录**，没有覆盖或删除任何旧目录）
- 最终源码（第 2 轮）：`W3/target-aarch64-r3-8b` 与 scratchpad `target-aarch64-r3-8b-clean` 各编一次（1m 47s / 1m 43s，日志 `logs-r3-8/final-build/`），产物 sha256 都是 `f735f8908c3d4710e4e26ca2bf66cb29060c3a9eddf494b0b2f5cb38167a1b67`、7,945,192 字节，`cmp` 无差异，且与已冻结件逐字节相同（文档注释不进二进制）；构建前后源码 sha 相同。
- 第 1 轮（文档注释挪位之前的源码）：
- 第 1 次：`W3/target-aarch64-r3-8` → `Finished … 1m 48s`，exit 0（`logs-r3-8/build-aarch64-1.log`）。
- 第 2 次：scratchpad `target-aarch64-r3-8-clean` → `Finished … 1m 44s`，exit 0（`logs-r3-8/build-aarch64-2.log`）。
- 两份都是 7,945,192 字节、sha256 `f735f8908c3d4710e4e26ca2bf66cb29060c3a9eddf494b0b2f5cb38167a1b67`，`cmp` 无差异；构建前后源码 sha 相同（`logs-r3-8/src-before-build1.sha256` = `src-after-build2.sha256`）。
- 冻结：`staging-r3/frozen-r3-8/g2-live-shadow` + `g2-live-shadow.sha256`（新目录）。`staging-r3/frozen/g2-live-shadow` 仍是 `5e7d5715…`，没有动。
- x86 产物（仅记录）：`/data2/t1p-r3-8/target/release/g2-live-shadow` `c89ed18c…5984`，12,848,424 字节。

## 6 命令（`N=/data2/t1p-r3-8`）
```
bash $N/tools/setup_r38.sh                 # 只读复制 FIX3 树 / target / inputs 到新目录
bash $N/tools/run_r38_replays.sh           # 11 组回放（等价 ×4 + 偏移 / 缺失 / sender）+ t2_equiv / strict_cmp
bash $N/tools/run_harness_r38.sh <new|base|baseh> <name> "$W" 1000000 [T2_POLLED_BASEFEE_SKEW=88000] [T2_DROP_HEAD_BASEFEE=1] [T2_SENDER=1 T2_CODE_REGISTRY=$N/inputs/code-registry.json T2_SLACK=1]
python3 $N/tools/analyze_r38.py            # -> $N/logs/r38-analysis/summary.json
bash $N/tools/final_validate_r38.sh        # 编译 / lib+bins / g2_sender×5 / source_scan / roundtrip+xcheck2+Python / --check-sender-config strace / 变异
```
