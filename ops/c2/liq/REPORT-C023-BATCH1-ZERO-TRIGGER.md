# REPORT-C023 批 1（09:36–10:06Z）0 触发归因 — c2-liq 10:41Z

**结论：B 型，确定性代码缺陷，不是行情清淡。按原参数 13:35Z 重跑仍必然 0 触发。**

## 证据
1. 行情不清淡：批 1 窗口 feed 共 93,913 笔，`to` 命中 registry 路由 13,473 笔，路由+选择器都命中 11,367 笔（约 6.3 笔/s）；首连 600 s 窗口为 3,441 笔。数据：`codex-t2/c2liq/c023/data/feed-20261012T09/10*.jsonl.gz` + `registry.json`（c2 本地脚本复算）。
2. runner 一条触发也没收到：共享 journal 中批 1 只有 RUN_START、30 SIGNED、30 ARMED、30 NOT_SENT_DISCARDED；**0 TRIGGER、0 TRIGGER_STALE、0 校验失败**。
3. 根因链路（新机部署件 sha `f7712a1f…` 与仓库 `ops/c2/liq/c020_controller.py` 相同）：
   - `c020_controller.py:226-229` `R046SharedTriggerSource._dispatch` 只在 `isinstance(event.get('calldata'), str)` 时生成触发。
   - 真实 Rust sidecar 的 `RecordEvent`（`rust_liq_feed/src/main.rs:103-120`）**没有 `calldata` 字段**，只有 `calldata_length` 和 `raw_tx`。
   - `c020_approved_v2/r046_runtime.py:92` 执行 `row.pop("raw_tx")`，只用它恢复 `from`，随后丢弃，也没有补出 calldata。
   - 因此每个真实事件都满足 `calldata is None`，触发条件永远不成立。
4. 为什么 E2E 通过：`ops/c2/liq/tests/test_c020_production_e2e.py:42` 的模拟事件直接带了 `'calldata': tx['data']`，与真实 sidecar 的结构不一致。

## 修复建议（发送路径代码 → codex，c2 审）
- 在 `r046_runtime.py` 的事件分支中，pop 之前先从 `raw_tx` 解出 calldata（复用已审的 `r028_feed_provider.signed_tx_fields`），写入 `row['calldata']`。recorder 仍只落元数据，不改。
- 也可以改为在 controller `_dispatch` 中由 `raw_tx` 计算。两种方案选一即可，但 `raw_tx` 必须继续传到 dispatch。
- E2E 的模拟事件改成真实 sidecar 结构（只带 `raw_tx`，不带 `calldata`），另加一条回归测试：真实结构 → 至少产生 1 个触发。
- 离线复核：用批 1 录制估算，修好后 1800 s 内候选约 11k 笔；按 50% 帧抽样仍远多于需要。受相邻发送 ≥30 s 的约束（REPORT-C020-R4），20 笔约需 10 min，放得进 1800 s 窗口。

## 对 13:35Z 的建议
- 不按原参数空跑。先修复（预计 ≤30 行加测试），用 mock 或回放录制证明能产生触发后，再在 13:35Z 或之后的盘中窗口重开 batch1。
- 修复期间长录制 619499 保持不动。

## 未决 / UNKNOWN
- 新机部署的 sidecar 二进制（4e935986）的 RecordEvent 结构是按仓库源码推断的，未对二进制输出做逐字段抓包核实。佐证：journal 中 0 触发、录制中 0 calldata。
- agy C023（PID 82752）的独立漏斗仍在跑，作为交叉核验，到了再附。

## agy 交叉核验验收（10:53Z，执行器 agy flash-medium，PID 82752）
- **接受**：漏斗计数与 c2 独立复算逐项一致（总 93,913 / 路由 13,473 / 路由+选择器 11,367；首连 32,216 / 4,430 / 3,441）；三份配置的路由、选择器、候选池一致且全小写。产物 `codex-t2/c2liq/c023/out/{REPORT-C023.md,funnel.json,c023_funnel.py}`。
- **驳回**：结论"A 型（行情清淡）"。agy 分析的是 `r028_feed_provider` 进程内路径，C020 实际不用这条路径；它没有读 `c020_controller.py` 的 `R046SharedTriggerSource._dispatch`。它说的"live config trigger_source=timed"也不成立：`c020_controller.py:58` 把 run_config 的 trigger_source 强制改成 `'feed'`。
- 根因结论维持 B 型（c2 和一级各自核实）。按规则部分接受，不做第二轮。
