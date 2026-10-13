# NAVI 2026-10-12 第二轮最终验收审计报告 (r2/REPORT.md)
> **状态**：[DONE] PARTIAL (第二轮最终验收，无第三轮) | 截止：2026-10-13T09:10Z

## 1. 触发复算与定标校验 (Reproducibility & Evidence Audit)
- **触发复现**：毛流入 $7,932.58，Payer Gas 成本 $1,530.53，净记账现金流 $6,402.06 USD。严格 `>5000` 与 `>=5000` 判定均触发（今日不受影响）。
- **哈希与时延**：69 份 raw 文件与 SHA256SUMS 100% 校验通过；DefiLlama 盯市价相对交易时延中位 -38s（区间 [-161s, +32s]），Top 3 为 [+3s, -15s, -13s]，回退 0 笔。
- **Gas归属纠偏**：53 笔交易均 sender==sponsor（无协议级代付）；SUI 余额变化已含 Gas 扣除，严禁二次扣 Gas；Top 3 为收款分离，共同所有权 UNKNOWN。

## 2. 机理证据与新人可执行性 (Mechanism & Reproducibility)
- 链上 effects 仅包含 balanceChanges 与 gas，无 PTB 指令/MoveCall/预状态，闪电贷 vs 现货代币本金 UNKNOWN。
- Top 3 真实代币转账成立（非空头），但缺乏预言机流水线与通道保证下，新人即时可执行复现性判定为 **UNKNOWN**。

## 3. 我方可得净额与条件场景推演 (Attainable Net Scenarios)
- 我方可证明净额区间判定为 **UNKNOWN**（无实盘胜率/延迟/竞价样本，严禁凭空发明保底净额区间或单日年化）。
- 纯条件公式：`net_one_match = observed markedcash - incremental gas - haircut - failed_attempts*failed_fee - infra`。
- 场景推演：零胜净额 = -假设亏损预算（如 -$100 或 -$296.54 USD）；命中 Top 2（观察记账净额 $1,830.42，同 Gas 且 1% 折价）净额 +$1,809.15 USD；+10% 顶 Gas/5% 折价/1 失败单净额 +$1,487.25 USD；命中 Top 4（记账净额 $277.08，1% 折价）净额 +$272.24 USD。

## 4. 成本权衡与战略决议 (Costs & Strategic Verdict)
- 增量基建：共享 U26D / 免费端点 WATCH 成本 = $0；专用节点与执行 RPC 真实报价 UNKNOWN（拒绝虚构报价）。
- 资本判定：Gas 资本为已证成本（Top 1-3 消耗 199/284/779 SUI，预算 390/390/3,182 SUI）；代币初始本金 UNKNOWN。用户要求资本明确方可执行。
- 战略决议：**结网（只读监控至 11/30，免费预算）/ execution 待命（SHELVE_EXECUTION）**。不因偶发集中而放弃，不因本金未知而盲动。

- 自动化复算文件：`ops/c2/nevm/NAVI_REVIEW/r2/audit.py` 及 `audit.json`（动态自算，零硬编码）。
