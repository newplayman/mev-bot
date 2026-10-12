# C112 真实录制回放验收（c2-gen 2026-10-12，执行器 agy flash-medium 一轮；零网络、测试 key）
结论：**ACCEPT 有界——回放如实证明：当前链路在真实输入下产出 0 条"本可发送"**。前置条件③未满足，且有一个结构缺口。
## 逐层（父核：opportunity_generator.py 行号）
- 层 0 observer：167 行，字段 100% 齐全；但 **167/167 `b0_censored=true`**（observer 启动时已处于可清算的存量坏账头寸，08:19Z 后无新增跃迁行）。
- 层 1 生成器：:122 censored 一律跳过 → 0。即使不跳过：**:152–155/:197 要求 repay_usd / route_depth_usd / est_profit_usd / loan_token_usd 四项，observer 与 G2 报价器都不产出**（G2 只给每市场 1 枚抵押品参考报价，无按头寸的偿还额、扣押量、按规模深度与利润）→ 永远 0 模板。另注册表 oracle_type=None（待一级审）→ :70–72 全过滤。
- 层 2 S0：上游 0；agy 用合成模板验证签名链路可用（broadcast=false，~2.6 ms），**合成样本不计入前置条件**。s0_continuous 需实时 WS 原始交易，a1 录制只有摘要，离线不可回放。
## 结构缺口（新）
- 缺"按头寸定价器"：可清算事件 → 读市场状态算 repay（seizable 与 LIF）、扣押抵押品量 → 按该规模报价（只读 quoter）→ est_profit / depth → 填四字段。没有它，S0/S1 都不会触发。
## 证据
- DATA/gen/c2/c112/replay/out/（REPLAY_REPORT_CN.md、replay_layers.json、cmd_log.txt、templates*.jsonl 均 0 行、*_hypothetical.jsonl 为合成）
