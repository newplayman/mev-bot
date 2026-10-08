# Implementation Plan & Task List: T009 Node Paired Remnant Ledger

## 一、方案目标与原则
1. **真实数据输入**：读取 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_actual_quoter_resolved_success_final_1244Z.json` 中的 4 笔真实链上 Dutch_V3 解析订单。
2. **拒绝虚假计算**：由于当前缺少同机配对采样运行时（`T009_nodepaired_runtime` 镜像尚在 PLANNED 阶段，无实际 AMM 状态），对当前 4 笔真实单严禁假报价为 0 或捏造负结论，必须准确输出 `rawremaining: None`，状态为 `NO_ACTUAL_AMM_STATE`。
3. **重用 ce659 整数数学引擎**：重用经过验证的 Uniswap V3 定点数与定精度整数数学算法（`TickMath` / `SwapMath`），在未跨 tick 或无完整 bitmap 时实施严格的间距边界截断（Reject on boundary contact），跨 tick 必须依赖严格的 initialized ticks / bitmap。
4. **严格防范假设漏洞**：
   - 原生 token（`0x000...`）与 WETH 比较必须具备显式 `withdrawTo` 证明，否则标为 `UNKNOWN`。
   - 缺失税率元数据时拒绝默认 0，标为 `UNKNOWN`。
   - 必须独立二次校验判据，不直接盲信主验证文件的 author 标志。
   - 跨区块/不同 head_hash 禁止混用。
   - 结论由判据变量动态组装，严禁写死结论性语句；禁止形容词替代计算；显式标记与剔除 DEGENERATE 退化项。

## 二、任务分解清单 (Task List)
- [ ] 任务 1：编写核心逻辑模块 `tools/chain_census/t009_node_paired_remnant.py`
  - 1.1 实现 ce659 定点整型数学函数与单区间精确报价器
  - 1.2 实现订单解析校验器（哈希一致性、Nonce状态、原生vs包装证明、税率检查）
  - 1.3 实现多 recipient / 多 token 独立剩余量（rawremaining）核算
  - 1.4 实现由判据变量驱动的动态判定语句生成器与退化检测器（DEGENERATE）
  - 1.5 实现命令行入口，支持处理真实 actual4 输入与合成注入镜像输入
- [ ] 任务 2：编写全面测试套件 `tests/test_t009_node_paired_remnant.py`
  - 2.1 覆盖 `required!=min`
  - 2.2 覆盖 `positiveflip`（正负随数据反转）
  - 2.3 覆盖 `noncelessIDwrong`
  - 2.4 覆盖 `hashmixed`（跨 block/hash 拒绝）
  - 2.5 覆盖 `incompletebitmap`
  - 2.6 覆盖 `amountwidth`
  - 2.7 覆盖 `negativeactualrawremaining`
  - 2.8 覆盖 `recipientaggregate`（多 recipient 隔离，不混加不混减）
  - 2.9 覆盖 `nativevswrapped`
  - 2.10 覆盖 `missingtaxdefault0拒`
  - 2.11 覆盖 `actual4nonfabrication`（真实 4 单不捏造）
  - 2.12 覆盖 `degenerate_detection`
- [ ] 任务 3：运行测试并执行台账生成
  - 3.1 运行 pytest 确保 100% 通过
  - 3.2 运行真实输入，输出结果至 OUT_DIR `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepairedremnant/`
- [ ] 任务 4：编写完整报告 `ops/tri3/T009_NODE_PAIRED_REMNANT_CN.md`
- [ ] 任务 5：Git 状态与提交核查（仅限允许文件，记录原件与最新 commit SHA，STOP writes）
