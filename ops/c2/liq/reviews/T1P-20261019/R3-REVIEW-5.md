# R3-REVIEW-5：R3-8 增量独立评审（独审 #5，非作者，针对性）

日期：2026-10-19。只读审查：没有 ssh、没有连网、没有读钥、没有删除任何文件。唯一的写入是本报告，以及对我自己的 `R3-REVIEW-4.md` 里一处计数笔误的勘误（见 §5）。

**被审范围**：W3 下 3 个文件相对 FIX3 的增量。
- `src/bin/g2_live_shadow.rs` `ab0043e1…`
- `src/g2_sender.rs` `21f25e8e…`
- `src/bin/g2_live_shadow_t2/replay.rs` `de518de9…`

**对照基线**：独审 #4 时我在 scratchpad 里复制的 FIX3 原文（`rv4/w3copy/`），sha 已逐个核对：
- `g2_live_shadow.rs` = `aba33fb8…`
- `g2_sender.rs` = `357f0584…`
- `replay.rs` = `e5fd0f8e…`（与 FIX2 的 BASE 清单相同）

所以本次是逐字 diff，不是推断。我也核了 W3：从 #4 报告写完到现在，`worktree/` 和 `python/` 里只有这 3 个文件变过。对 BASE 清单的检查结果：不符的只有本轮 4 个 Rust 文件、2 个 Python 文件和 pytest 缓存。

行号缩写：`SH:` = 改后的 `g2_live_shadow.rs`，`S:` = 改后的 `g2_sender.rs`。

---

## 0. 裁定：**ACCEPT_WITH_FINDINGS**

| 级别 | 数量 | 说明 |
|---|---|---|
| BLOCKER | 0 | — |
| SHOULD-FIX | 1 | R38-SF-1：sender 模式下，启动时的健康闸被悄悄去掉了 |
| 需关注 | 3 | R38-A-1 r2 摘要变了，换装要用新二进制；R38-A-2 #4 的 SF-1、SF-2 仍未修；R38-A-3 全执行路径仍用轮询值 |
| NIT | 2 | R38-N-1、R38-N-2 |

- R3-8 的主修复是对的，范围也很干净。sender 拿到的 base fee 只有一个来源：头 N 自己的 `baseFeePerGas`。头里缺这个字段时，sender 模式 fail-closed，不回退到轮询值。
- 下游的签名期资金闸一个都没放宽（§1 第 3 问）。
- **S1（readonly）可以用 `staging-r3/frozen-r3-8/g2-live-shadow`（`f735f890…`）推进**：readonly 不发交易，R38-SF-1 对它没有资金影响。
- **S2（live）之前**，R38-SF-1 需要修好或由一级明确豁免。修法是一行加一个单测。

---

## 1. 五个必答问题

### (1) sender 模式下，还有没有任何路径会把"不是头 N 的" base fee 交给 sender？——**没有**

我把能进入 sender 的路径逐条列出来，只找到一条：

1. `ns_decide` 第 549 行：`basefee` 只来自 `ns_head_basefee(hd.basefee, …)`（SH:528-532）。其中 `hd` 就是本轮要处理的那个头 `h.head`（SH:536）。
2. 这个值流向：
   - `PipeIn.basefee`（SH:601），用于算 gas_cost、净利、minProfit（SH:1136-1140）；
   - REVM 模拟（SH:618，`simulate_candidate`：`benv.basefee` 和 `gas_price` 都用它，SH:841-842）；
   - `signer.shadow(…, basefee as u128, …)`（SH:620）→ `send_path`（SH:1220）→ `CandidateIn { base_fee, prepared_max_fee: prepared_max_fee_for_block(base_fee) }`（SH:1203）。
3. 同一个候选的 `block` = `hd.number`，`block_hash` = `hd.hash`（`set_ctx`，SH:458）。base fee、块号、哈希三者都来自同一个头。
4. 头的唯一生产来源是节点 newHeads 的解析函数 `parse_nh_msg`（`g2_nodestate.rs:36-47`）。`baseFeePerGas` 字段格式不对时整个头解析失败，事件变成 `NsEvt::Bad`，结果是 UNKNOWN；字段缺失或为 `null` 时得到 `None`。生产代码里没有其他地方构造 `NewHead`（grep 结果：只有单测和 cfg(test) 的回放 harness）。
5. 仍然读轮询值的只有全执行（feed）路径（SH:1432-1435、1466-1471）。它到不了 sender，理由有三：
   - sender 模式强制 `--fullexec=0`，否则直接退出（SH:1565）；
   - `process_frame` 只在 `args.fullexec` 为真时才调用（SH:1689）；
   - sender 只挂在 nodestate 的 signer 上（SH:1652）；引擎的 signer 在构造时 `sender: None`（SH:1188），之后没有任何地方给它赋值。
6. 交给 `ns_head_basefee` 的 sender 模式判断是 `c.signer.sender.is_some()`。生产代码里 sender 只在启动时挂一次（SH:1652），之后没有 `take` 或置 None 的代码。只有 cfg(test) 的 replay 会重建 sender。

### (2) 头里缺 baseFee 时，fail-closed 是否真的不回退？——**是的，不回退。但有一个相关的新缺口（R38-SF-1）**

- 缺失：`None if sender_mode => return Err("head_basefee_missing")`（SH:529）→ `unk(r)` → `NODESTATE_UNKNOWN`（SH:549）。这一步在任何池读取、报价或 sender 调用之前。传进来的轮询值在 sender 模式下根本不会被读。
- 等于 0：返回 `basefee_unknown`（SH:530），与 FIX3 相同。
- 格式不对：整个头解析失败，见上面第 4 点。
- 证据：
  - 作者的回放 `v2-drop-new-sender`：252 个有效头全部是 `head_basefee_missing`，sender 报告 0 份（`logs-r3-8/amd-mi50/v2/r38-analysis-v2-summary.json`）。
  - 单测 SH:1981。
  - 变异 R3-8-a（改成回退）被测试杀掉。
- **但是（R38-SF-1）**：FIX3 的 `if c.sh.basefee == 0 { basefee_unknown }`（FIX3 原文 SH:540）其实还隐含了一道启动闸。`sh.basefee` 只有在 `health_main` 第一次成功轮询、并读到 bf>0 之后才会被写入（SH:645）。也就是说，FIX3 在第一次健康轮询成功之前，每个头都是 UNKNOWN。R3-8 在 sender 模式下完全不看轮询值，单测 SH:1979 还特意写了"还没轮询过也照常出候选"。问题在于 `node_paused`（节点落后或在同步时暂停）默认是 `false`（`#[derive(Default)] struct Shared`，SH:279-284），只有 `health_main` 才会改它（SH:646/648）。所以在第一次健康轮询完成之前（这次 RPC 最长可等 5 s 超时，SH:1571），"节点落后 / 正在同步"这道闸实际上没有生效。详见 §2。

### (3) gas_cost、`prepared_max_fee = 3×bf`、费用地板、minProfit 会不会因此放宽任何资金闸？——**不会，只是更准**

- 签名期的所有资金闸都以 `c.base_fee` 为输入，而 sender 预检强制要求它等于节点 latest 的 baseFee，并且 latest 的哈希必须就是块 N（S:1492-1493）。闸本身一字未改：
  - `effective_fee_cap = min(prepared, 3×base)`（S:602-606）；
  - 费用地板 `required_min_profit(节点 estimate, fee)`（S:607、1503-1504）；
  - 预算 `worst_case = gas_limit×fee` 不超过 `effective_cap`（S:1506-1509）；
  - stage-A 的 `max_fee_per_gas_wei` 和 `base_fee_wei`（S:1518-1520）。
- FIX3 里能过预检的候选，同样必须满足"`c.base_fee` = 节点 latest bf = 块 N 的 bf"。所以闸能接受的 base fee 取值集合与 FIX3 **完全相同**。R3-8 只是让本该过的候选能过，不再大面积死在 `BASE_FEE_MISMATCH` 上。
- 引擎侧的 gas_cost、净利、calldata 里编码的 minProfit（SH:1136-1140），以及 REVM 的 gas price、block basefee，从"上次轮询时那个块的值"（可能偏高也可能偏低）变成了"块 N 的真值"。作者 §3(b) 的证据显示：FIX3 加 +88000 偏移后有 37 块金额变化、0 块 outcome 变化，而 R3-8 加偏移后 256/256 不变。这说明引擎已经不再吃轮询值。
- `S:1435` 只是在报告里加了 `candidate_base_fee`，判定表达式没变。
- g2_sender.rs 的 diff 只有这一行，外加一个单测（S:3225-3236，测试函数在 S:3227）。

### (4) replay 的两个旋钮有没有可能在生产 CLI 下被触发？——**不可能**

- `replay.rs` 是通过 `#[cfg(test)] #[path = "g2_live_shadow_t2/replay.rs"] mod t2_replay;` 引入的（SH:1852-1854），里面的入口函数都是 `#[test] #[ignore]`（replay.rs:85-86、204-205）。release 构建根本不编译它。
- 证据：
  - R3-8 aarch64 构建的 dep-info（`target-aarch64-r3-8b/…/g2-live-shadow.d`）共 66 个输入，不含 `g2_live_shadow_t2/*`。
  - 冻结件 `staging-r3/frozen-r3-8/g2-live-shadow`（`f735f890…`）中 `T2_POLLED_BASEFEE_SKEW`、`T2_DROP_HEAD_BASEFEE`、`T2_BASEFEE_OVERRIDE`、`T2_SENDER`、`T2_MODE`、`polled_basefee_skew_r3_8` 出现次数全部为 0；新增的字符串 `head_basefee_missing`、`basefee_source`、`candidate_base_fee` 都在。
- 另外，生产启动脚本用 `env -i` 启动，本来就不会继承这些环境变量。

### (5) 块 91656771 的 UNKNOWN 标签差异，作者归因于 `diagnose_quotes` 的 3 ms 墙钟截止，成立吗？——**成立**

- 代码：`g2_universe.rs:535-545` 中，`search_bounded_cycles_until(…, Instant::now() + 3 ms)`（L539）。3 ms 内一个环都没枚举到，就记 `no_cycle_through_touched_pools`（L540），这正是观察到的那个标签。这段只在"没有候选、状态 Unknown、touched 非空"时运行（SH:1069）。它的输入是 graph、touched、states、windows、费率表，**不读 base fee**。`g2_universe.rs`（`6371c4a6…`）与 BASE/FIX3 逐字节相同。
- 日志：
  - 同一个 R3-8 二进制自己的两次运行对比（`v2-strict-new-a-vs-b.txt`），在同一块上出现同样的差异，差异键只有 `discovery` 和 `reason`。
  - 换 FIX3 b 对比 R3-8 的重跑（`v3-t2equiv-base-b-vs-new-b-rerun.txt`、`v3-strict-…-rerun.txt`）：256/0，决策 256 相同，`projection_sha256` 一致。
- 两边的 outcome 都是 `NODESTATE_FAIL_CLOSED_PRE_SIGN`、`candidates_found=0`，所以不是决策差异。只是诊断标签受机器负载影响不稳定，属于原有问题（R38-N-1）。

---

## 2. 发现表

| ID | 级别 | 文件:行 | 问题 | 可复现的失败场景 | 建议 |
|---|---|---|---|---|---|
| **R38-SF-1** | SHOULD-FIX（仅 S2 有资金面影响） | SH:549（sender 模式不看轮询值）；SH:1979（单测把"还没轮询过也出候选"定为期望行为）；SH:279-284（`node_paused` 默认 false）；SH:631-648（只有 `health_main` 会设暂停）；FIX3 原文 SH:540 | FIX3 的 `basefee==0 → UNKNOWN` 同时起着"健康线程至少成功轮询过一次，节点落后/同步状态已经评估过"的作用。R3-8 把 base fee 的来源换成头之后，这层隐含的闸也一起没了。现在第一次健康轮询完成之前，`node_paused` 一直是默认的 false | 进程刚启动，比如在 live 下被巡检重启；签发器仍在跑，10 s 内就会发来租约。此时节点在追块或卡住，落后 30–60 s。第一次健康 RPC 很慢，最长 5 s 超时（SH:1571），而 newHeads 照常推头 → `node_paused` 仍是 false → 用落后的头 N 构建候选。sender 自己的检查用的是同一个节点（latest==N，块号差 0），所以都会通过；deadline = 头时间戳 + 60 s（`g2_calldata.rs:91`）仍在未来，S:1468 也过 → 签名并提交一笔 `maxBlock=N+1` 的交易，而真实链早已越过 N+1 → 链上 revert 或被拒，白花 gas，还会计入 rollback 计数。概率低：健康线程比 ns 线程先启动（SH:1615 对 SH:1663），ns 线程还要先做 warmup（SH:418）。但这是本轮对 fail-closed 性质的回退 | sender 模式下保留"至少有一次成功健康轮询"作为存活闸，但不用它的值。例如在 `ns_head_basefee` 之前加：`if c.signer.sender.is_some() && c.sh.basefee.load(..) == 0 { return unk("health_not_yet_polled") }`；更干净的做法是加一个 `health_ok_once` 标志。把 SH:1979 那条断言改成"sender 模式没轮询过就 UNKNOWN"，再加一个变异用例 |
| R38-A-1 | 需关注 | `staging-r3/frozen-r3-8/`；README S1.1 | 二进制从 `5e7d5715…` 变成 `f735f890…`，**r2 候选摘要随之改变**。我用 #4 沙盒里的 python-manifest（41 个文件，与 W3 现状逐个核过，没有变化）加上同一公式重算：`5e7d5715` 得 `ad0cbfff…`（与 #4 和作者的结果一致，说明算法对）；`f735f890` 得 **`73cfdf03afdfac1c877790e6d56b90d505cb7c8a7fdc1c5bf78961b861c45235`**。#4 报告里给的 `ad0cbfff…` 已经作废 | 一级如果用旧的 `frozen/`（5e7d5715）去 freeze，或者终审记录绑定了旧摘要 → S2 DRY 会 FAIL（安全方向，但白白浪费一轮） | S1 freeze 用 `--binary staging-r3/frozen-r3-8/g2-live-shadow --binary-sha f735f890…`；终审记录要绑定 freeze 输出的摘要，预期就是 `73cfdf03…`；建议把旧的 `frozen/` 改名或标注为已取代 |
| R38-A-2 | 需关注 | #4 的 SF-1、SF-2 | 两项仍未修。R3-8 构建的 dep-info 显示 66 个编译输入中有 41 个在 rh_preexec 之外，freeze 的源码清单照样覆盖不到。临时办法（freeze 前跑 `shasum -c BASE-FIX2-MANIFEST.sha256`）照旧适用：本轮核过，不符的只有预期文件 | 同 #4 | 同 #4 |
| R38-A-3 | 需关注 | SH:1430-1435 | 全执行（feed）路径仍用轮询的 base fee，只加了注释。sender 到不了这条路径（见第 1 问第 5 点），只影响 `--fullexec=1` 的影子统计 | — | 同意作者另外立项 |
| R38-N-1 | NIT | `g2_universe.rs:539` | 诊断用 3 ms 墙钟截止，机器负载高时原因标签不稳定，影子等价比对会出现假"决策差异"。这是原有问题 | 负载高时的回放 | 改成按枚举的环数截止，或者 strict 比对不把诊断标签算作决策 |
| R38-N-2 | NIT | SH:549 | 调用点没有单元测试或变异覆盖（作者说要建完整的 NsCtx），只由回放间接证明。sender 模式的判断 `c.signer.sender.is_some()` 也没有直接测试 | 以后有人改调用点时可能悄悄回到轮询值 | 把"(头, 轮询值, sender 模式) → base fee"整个封进一个可测函数，调用点只剩一行；或者用 replay 的 skew 检查当回归闸（例如要求 `basefee_source=head` 且 `candidate_base_fee` = 头） |

---

## 3. 我做了什么（全部只读，或在 scratchpad 里）

1. 逐字 diff：用 scratchpad 里 FIX3 的 3 个文件（sha 核过）对比 W3 的 3 个文件。`g2_sender.rs` 只改了报告的 1 行，外加 1 个测试；`g2_live_shadow.rs` 改了新函数、调用点、注释和测试模块；`replay.rs` 改了两个旋钮和 summary 字段。
2. `shasum -c BASE-FIX2-MANIFEST.sha256`：不符的只有本轮 4 个 Rust 文件、2 个 Python 文件和 pytest 缓存。`g2_universe.rs`、`g2_nodestate.rs`、`g2_calldata.rs` 与 BASE 相同。
3. 静态追踪 base fee 的全部使用点（grep `basefee|base_fee`）、`NewHead` 的所有生产者、`sender` 的赋值点和 `process_frame` 的调用条件，结论见 §1 第 (1) 问。
4. 读 `health_main` 和 `Shared` 的默认值，从而发现 R38-SF-1。
5. 冻结件：`frozen-r3-8/g2-live-shadow` 的 sha = `target-aarch64-r3-8b` 产物 = `f735f890…`，aarch64 static stripped。用 `grep -a -c` 查字符串（第 4 问）。解析 dep-info：66 个输入，不含 replay 和 unit 模块。
6. 复核作者的证据日志：`logs-r3-8/amd-mi50/v2/` 下的 `v2-t2equiv-*`、`v2-strict-*`、`v3-*-rerun`、`r38-analysis-v2-summary.json`。偏移、缺失、sender 三组的数字与作者报告一致。
7. 重算 r2 摘要（R38-A-1）：用标准库 Python 按 `canonical_json({"rust_sender_binary_sha256", "python"})` 计算，并用旧二进制复现出 `ad0cbfff…` 来验证算法。

没有跑 `cargo test`：Mac 上 flock 不受支持，与 #4 相同。Rust 测试结论依据作者 amd-mi50 的日志（`v2/test-lib-bins-final.log` 242/2/2，变异 21/21）。

## 4. 未覆盖范围
- 没有在真实节点上验证 newHeads 一定带 `baseFeePerGas`（作者说实盘一向带）。S1 换装后，看事件行里 `basefee_source=head` 的占比、`head_basefee_missing` 是否为 0、`BASE_FEE_MISMATCH` 是否消失。
- 没有独立重编 aarch64，理由同 #4。
- 没有量化 R38-SF-1 的实际时间窗口。这取决于盒上第一次健康 RPC 和 ns warmup 各自的耗时，S1 之后可以从日志里的启动时间戳估算。

## 5. 对独审 #4 报告的勘误
`R3-REVIEW-4.md` 的 SF-1 和 §3 第 9 条把 dep-info 的计数写成了"63 个输入，38 个在 rh_preexec 之外"。分项（rh_core 5、rh_discovery 7、rh_hotpath 14、rh_quote 7、rust_fastpath 5、config 2、.git/HEAD 1）没错，但合计应为 **66 个输入，41 个在外**（rh_preexec 内只有 `src/` 的 25 个）。已在 #4 报告原文里改正并标注。结论和级别不变。

## 6. 审查时各文件的 sha256
被审（W3）：
```
ab0043e13d7a2aad60b2f83df2e7b2476031cf55ad124f2cd54215cfafc2bbe6  worktree/rh_preexec/src/bin/g2_live_shadow.rs
21f25e8eba74f1745368a6a81190b52443fa082e387892dd7689541e2e3f799c  worktree/rh_preexec/src/g2_sender.rs
de518de96dc6b82a23ef25d4d5f21c44db4335f68ebb636fcf9ed12c57c726b0  worktree/rh_preexec/src/bin/g2_live_shadow_t2/replay.rs
143b958aa96af35333199e0c86115a089fadb2a4616bd752ccad961e9964887d  worktree/rh_preexec/src/g2_stage_a_runtime.rs   (未变)
6371c4a6226a7035159f2ed7bbb7eec49692e3ca9639618b44eb7dd00d91fe90  worktree/rh_preexec/src/g2_universe.rs        (未变，第 5 问引用)
f1731fbabc71259fa3d007a3124d28cab779eb1e76b0217d80051dfa2b82d47b  worktree/rh_preexec/src/g2_nodestate.rs       (未变，第 1/2 问引用)
52385b97f5db38f34baa1300f7b556fc063af73847c3e8ebf2b3012f5f6c9eca  worktree/rh_preexec/src/g2_calldata.rs        (未变，R38-SF-1 引用)
c51a7fa2c3a48d4986c02f7a5509a5264ef713a31600f93318fd7f163f1450d7  CHANGES-R3-FIX3-RUST.md
23f09f00bf410aff46dbe4581683b9776df11ec6b11c0d3f3c79f979ebc7d388  reports/R3-8-RUST-TEST.md
f735f8908c3d4710e4e26ca2bf66cb29060c3a9eddf494b0b2f5cb38167a1b67  staging-r3/frozen-r3-8/g2-live-shadow
```
对照基线（FIX3 原文，scratchpad 副本，sha 与 #4 记录一致）：
```
aba33fb859e23533758f0baa47b3255feba96ad3ae5312b88659da72e6019bcb  g2_live_shadow.rs (FIX3)
357f05844389d8ae278eb698ff74f3512af234c9bd350dc339826d81884990ec  g2_sender.rs (FIX3)
e5fd0f8e2f0c9930f5f261d3a36c7a341976d1036a6cdba9f07ce7fbb2723f75  replay.rs (FIX3 = FIX2)
```

---

## 7. #5b 追加复核（非作者）：R3-9 是否关闭 R38-SF-1；#4 的 SF-1 / SF-2 是否关闭

本节于 2026-10-18T22:5xZ（UTC）写入。约束与前面相同：只读，没有连网，没有删除任何文件，本节之外的报告内容没有改动。

### 7.0 结论

| 项 | 结论 |
|---|---|
| R38-SF-1（sender 模式启动期健康闸） | **已关闭**。剩一个微秒级竞态窗口，记为 NIT R39-N-1 |
| #4 SF-1（freeze 源码清单覆盖面） | **已关闭**。`--dep-file` 闸目前是可选项，建议 live 必选（R39-N-2） |
| #4 SF-2（live GO 的 live-r3 监护闸） | **已关闭** |

到这里，#4 和 #5 的 SHOULD-FIX 全部关闭。#5 的总裁定（ACCEPT_WITH_FINDINGS）不变，剩下的只有需关注和 NIT。

### 7.1 R3-9：`g2_live_shadow.rs` `4c63b3cc…`

**怎么比的**。scratchpad 里没有保留 R3-8 的原文 `ab0043e1…`，所以我拿当前文件和我留存的 FIX3 原文（`aba33fb8…`）做 diff。结果等于"#5 当时审过的 R3-8 增量"加上 R3-9 的改动，别无其他。R3-9 相对 R3-8 只多出三处：
- 两行文档注释；
- SH:531 一行代码：`if sender_mode && polled == 0 { return Err("health_not_yet_polled") }`；
- 单测 SH:1982-1985：原来那条"还没轮询过也照常出候选"的断言，改为期望 `health_not_yet_polled`；另新增两条断言（sender 模式头缺 baseFee 且未轮询 → `health_not_yet_polled`；影子模式未轮询、头有值 → 用头值）。

`g2_sender.rs`（`21f25e8e…`）、`replay.rs`（`de518de9…`）、`g2_stage_a_runtime.rs`（`143b958a…`）都与 #5 时相同。

**为什么说已关闭**：
- 闸在 sender 模式下是函数的第一步，早于取 baseFee 的任何分支。
- 它只用"轮询过没有"这个事实，不用轮询到的值；sender 拿到的 baseFee 仍然只来自头 N，#5 第 (1) 问的结论不变。
- `sh.basefee` 只会在 `health_main` 成功轮询、且 bf>0 时写入（SH:648），之后再也不会被清零。所以闸放行就等于"至少有一次成功轮询，并且 `node_paused` 已经被评估过"（SH:649）。之后健康轮询失败会把 `node_paused` 置为 true（SH:651），这条闸照旧生效。
- 影子模式行为不变。
- 作者的变异 `R3-9-health-gate`（删掉这一行）被单测杀掉，变异总数 22/22。

**冻结件**：`staging-r3/frozen-r3-9/g2-live-shadow` sha 为 `d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4`，与 `target-aarch64-r3-9` 的产物相同；aarch64、static、stripped；含 `health_not_yet_polled` 字符串；`T2_*` 旋钮字符串 0 个。构建前记录的源码 sha（`logs-r3-9/src-before-build1.sha256`）就是 `4c63b3cc…`。

**r2 摘要**：我用 #5 的同一公式和同一份 python 清单，对 `d63597ec` 算出 `3a38ba1edcc08ac74035cd24be5d759dc128fe1e64bed6ea55bd7f6a3dcfcb0e`。一级刚生成的冻结包 `staging-r3/out/g32s-20261018T225742Z` 的 FREEZE-RECORD 也是这个值（我只读，没有碰它）。对它而言，#5 R38-A-1 给出的 `73cfdf03…` 也已被取代（一级的 R3-8 冻结包 `g32s-20261018T222029Z` 记录的正是 `73cfdf03…`，与我的预测相同）。终审记录应绑定 `3a38ba1e…`。

**R39-N-1（NIT，微秒级竞态）**：
- 写入顺序：`health_main` 先写 `basefee`（SH:648，Relaxed），再写 `node_paused`（SH:649，SeqCst）。
- 读取顺序：`ns_decide` 先读 `node_paused`（SH:549），再读 `basefee`（SH:552）。
- 竞态：如果第一次成功轮询恰好落在 ns 线程这两次读之间（相隔只有几条语句，微秒级），这一个头会读到默认值 `paused=false`，又读到 `polled>0`，于是放行。下一个头（约 100 ms 后）就正常了。要出事，还得同时满足"节点落后"，概率可以忽略。
- 建议（顺手修即可）：把 sender 模式的这道闸挪到 `node_paused` 检查之前（读用 Acquire）；`health_main` 改为先写 `node_paused`，再用 Release 写 `basefee`。

### 7.2 #4 SF-1：freeze.sh `3fb84d4d…`（对照 #4 的 `8962fd18…`，scratchpad 留有原文）

- `src_manifest()` 现在覆盖 `worktree/` 下全部文件，只排除 `target*/`、`__pycache__`、`.pytest_cache`、`.DS_Store`、`._*`、`*.pyc`。我在 scratchpad 用 `SOURCE-MANIFEST` 生成了一份当前 W3 的清单：**307 个文件**，其中 rh_core 18、rh_discovery 20、rh_hotpath 30、rh_preexec 159、rh_quote 22、rust_fastpath 11、config 2、python 45。#4 指出漏掉的兄弟 crate 和 `config/*.toml` 都在里面了。
- 新增 `--dep-file` 闸（`tools/g32_depfile.py`，`623c69cd…`）。我通读了它：没有 `g2-live-shadow` 的规则、规则的 target 不是正在冻结的二进制（按 sha 比）、输入在 dep-root 之外、存在的输入不在清单里、输入的 mtime 晚于 `.d`，任何一种都拒绝；不存在的输入（`.git/HEAD`）记为 ABSENT 放行。文件内容本身由 FREEZE 原有的"源码 = 清单"diff 闸负责。
- **正例**（我实跑）：R3-9 的 `.d`（`21693efd…`）加我生成的清单，`--binary-sha d63597ec…` → `status OK`，66 个编译输入、65 个在清单内、1 个 ABSENT（`.git/HEAD`），fails 0。
- **反例**（我实跑沙盒 `run-sandbox.sh` `36578752…`，新目录 `rv4/sbx4`）：127/130。3 个 UNEXPECTED 都是 SF1d/m/o，原因是这三条用的是 **FIX3 那次构建的 `.d`**（`target-aarch64/`，二进制 `5e7d5715`），而 `g2_live_shadow.rs` 和 `g2_sender.rs` 之后被 R3-8/R3-9 改过 → 闸报 `BUILD_INPUT_MODIFIED_AFTER_BUILD`。这正好说明闸能拦住"拿旧二进制配新源码"的情况，**不是缺陷**；沙盒的正例需要把基准改成 r3-9 的 `.d` 和二进制。运行前后 staging-r3（不含 `out/`、`logs/`）的 sha 不变。
- 另：我运行期间看到一级在 22:57:42Z 生成了 `out/g32s-20261018T225742Z`，那不是我产生的。我第一次运行因为 macOS 没有 `timeout` 命令，根本没有启动；第二次输出写在 scratchpad。一级这次冻结的 FREEZE-RECORD 显示 `frozen_source_files=307`、`dep_file_gate.status=OK`、`covered_by_manifest=65`、二进制 `d63597ec`。
- **R39-N-2（NIT）**：不给 `--dep-file` 只打 WARN，照样冻结。建议 live 变体（以及正式的 S1）把它设为必选。

### 7.3 #4 SF-2：cutover.sh `82bafea6…`（对照 #4 的 `a3918657…`）

- 新增 GO 第 9b 步，只在 live 且 `LIVE_MONITOR=live-r3` 时存在，位于 exit 23 检查之后、"GO 10a reconcile"之前。它最多等 30 s，直到 `<run>/monitor-live-r3.jsonl` 出现首个样本，然后要求以下全部满足，否则 **exit 25，对账器和签发器都不起**：
  - 监护进程存活；
  - 首行 `live_r3.broadcast_cap` 是 int（排除 bool）且等于 `EXPECT_BROADCAST_CAP=20`；
  - `extension_ledger` 等于 sender 配置里的 `extension_ledger_path`；
  - `extension_ledger_error` 为 null；
  - 首个样本里没有可执行的停止原因。
- 监护启动后会立刻写首行和第一个样本（第一次循环发生在 sleep 之前），所以 30 s 足够。
- #4 指出的两个失败场景都被覆盖：监护启动即退出 → 进程不在 → exit 25；读不到上限 → `broadcast_cap=None` → exit 25。
- diff 里另有 A-2 的缓解：DRY 中可选的 `PRECHECK_SUBMIT_URL=1` 探针，GO 中忽略。我只看了 cutover 里的调用位置，`g32_submit_probe.py`（`ab41c2d3…`）的实现没有细审。
- 局限：这道闸只在 GO 当时核一次，之后监护如果死掉不会被发现（与 #4 相同的残余，可接受）。

### 7.4 本节没有覆盖
- 监护 `monitor_live_r3.py` `20a0570b…` 的 §10 改动（账本计数参与累计上限），以及 `g32_submit_probe.py`，都没有逐行审。
- 没有在 Linux 上执行 cutover。
- 没有独立重编 R3-9 的二进制。

### 7.5 本节涉及文件的 sha256
```
4c63b3ccbd80ff9a8d8f0d08bf740e25033cc7cd12de7285685ef75c38b2e0f8  worktree/rh_preexec/src/bin/g2_live_shadow.rs (R3-9)
21f25e8eba74f1745368a6a81190b52443fa082e387892dd7689541e2e3f799c  worktree/rh_preexec/src/g2_sender.rs (同 R3-8)
de518de96dc6b82a23ef25d4d5f21c44db4335f68ebb636fcf9ed12c57c726b0  worktree/rh_preexec/src/bin/g2_live_shadow_t2/replay.rs (同 R3-8)
143b958aa96af35333199e0c86115a089fadb2a4616bd752ccad961e9964887d  worktree/rh_preexec/src/g2_stage_a_runtime.rs (同 FIX3)
d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4  staging-r3/frozen-r3-9/g2-live-shadow
21693efd80d58a9fc7c3f4459853a01e17fae7de0b4c8a2b106a2b8cf671f911  target-aarch64-r3-9/aarch64-unknown-linux-musl/release/g2-live-shadow.d
3fb84d4ddcb404816a63a4cc9f956d7042de52ff30315466ea3556d3028820d0  staging-r3/freeze.sh
82bafea68a19d3f82d1f1089b8644113fa906e63e5df2ddb7a5afee3bd606e8a  staging-r3/cutover.sh
623c69cd3e399dc065d3d60af417dd71192179d36638fc33d04713072a4f9cf3  staging-r3/tools/g32_depfile.py
36578752f28bbc8d3e49efc2b6eae367b4469135cfed65e4510030813afff000  staging-r3/sandbox/run-sandbox.sh
2f5b988459941a943c4f3b140122da08370cd2f865e198e78cc283659d2ea97d  CHANGES-R3-FIX3-RUST.md
6a30afe98823b49cf8c470e07d5e433f2dfcb7e56da2c36f1e8107943f5318b4  reports/R3-9-RUST-TEST.md
043f22626818a6bb650b14f986bcd9fdc321620652bf327fe98d2b577036226e  reports/R3-PACKAGING-SANDBOX.md
```
