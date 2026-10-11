# DECISION_GATE.json 现状说明（不修改决策门本身）

日期：2026-09-27｜基线：`main@fcef5aa`

**本文件不修改 `DECISION_GATE.json` 的任何字段。** 该文件是一份决策产物（decision artifact），只应由重新走一遍评估流程、产出新证据的人来更新，不应被文档整理任务顺手改掉。本文件只说明：现在的判词是什么、它评估于什么时间点、为什么它不因为后续代码工作而自动失效，以及 S1–S3 影子会话要产出什么证据才能推动它更新。

---

## 1. 当前判词

```
implementation_status: SUPERSEDED_INSUFFICIENT_EVIDENCE
verdict: INSUFFICIENT_EVIDENCE
evaluated_at_utc: 2026-09-23T08:00:00Z
baseline: codex/audit-9fc5044-fixes
permitted_next_step: BOUNDED_RAW_CAPTURE_AND_ONE_REAL_ROUTE_CALIBRATION
not_authorized: [signing, broadcasting, deployment, automatic_paid_service, node_purchase]
```

来源：仓库根 `DECISION_GATE.json`。

这份判词本身推翻了更早的两个判词（`historical_superseded_verdict`）——`NO_ROOM_FOR_NEW_ENTRANT`（经济结论）与 `NOT_REACHABLE`（可达性结论）——理由是那两个更早判词依赖未经验证的外推（固定 $28.50/天、6.2 倍乘数）和假设性的 $450/月节点成本基线，而不是完整的、闭环的实测。

## 2. 为什么这个判词"早于 R14–R19"，以及为什么这不代表它已经过期

`evaluated_at_utc` 是 2026-09-23，基线是 `codex/audit-9fc5044-fixes`。而仓库自 R14 起（大量早于、也持续晚于 9/23）做的所有工作——RH/BSC 双链采集与雷达、R16 起的 zero-RPC 流式 shadow 收敛判定、R17 的免费时钟与 403 修复、R18 的收敛判定纠偏/RU 节流/可复判记录、R19 的本地报价解码/Governor 生命周期/ArbPlan 构建器/RU 裁剪——**没有一项是在 9/23 评估这份决策门时已经完成的**，也没有一项在事后**自动**让 `INSUFFICIENT_EVIDENCE` 变成别的结论。

原因很直接：`DECISION_GATE.json` 的 `verdict` 回答的是"有没有观察到足够的、可信的经济证据来支持进入市场"，这是一个**关于观测数据本身**的判断，不是"代码是否实现了某个功能"的判断。R14–R19 主要修的是**采集/模拟基础设施的正确性**（比如 R18 修的"延后判定会把 LOSE 误判成 WIN"这种系统性偏乐观缺陷）——这些修复提高了**未来**采集到的数据的可信度，但**不会让过去已经采集、且已经被 9/23 评估过的数据变得更多或更好**。换句话说：基础设施修好了，不等于已经用修好的基础设施重新测过一遍。

`observed_sample_facts` 里的关键数字（200 个候选样本、26 个分类为闭环套利、9 个已验证获利、`daily_market_net_profit_usd: null`）也没有变化——它们仍然是 9/23 的数字，因为本次交接没有重新跑评估。

## 3. S1–S3（9/28–9/30）必须产出什么证据

`docs/r18/DISPATCH_R18_CN.md` §6 定义的门槛，是主脑用来给"10/1 微实盘"提建议的依据，**不是**用来直接改写 `DECISION_GATE.json` 的自动规则——但它们是目前仓库里最接近"下一步该收集什么证据"的具体清单，摘录如下，逐条标注它对应 `DECISION_GATE.json` 哪个字段：

| dispatch §6 门槛 | 对应 DECISION_GATE.json 字段 | 说明 |
|---|---|---|
| 1. S1–S3 中至少 2 个完整会话，有效样本占比 ≥70%，每个会话有效样本 ≥30 个事件 | `data_state.exact_route_quotes`（当前 `PENDING_REAL_BOOTSTRAP_AND_CLOSED_LOOP`） | 有效样本定义见 `docs/HANDOVER_CN.md` §7；这是把"待启动的真实路线报价闭环"从 pending 变成有数据的关键一步 |
| 2. 30ms 提交延迟假设下，按事件统计的 WIN 率 >0，且 WIN 事件预测净利合计 > 同期 gas 成本 ×3 | `observed_sample_facts.daily_market_net_profit_usd`（当前 `null`） | 目前仓库里 34,274 条真实闭环报价里只有 7 条为正（见 `evidence/audit10/...` §2.2），这条门槛是在问：修正判定逻辑后的新数据，是否仍然只有稀少的正值，还是能给出一个站得住的日净利估计 |
| 3. 12ms 到 60ms 结论方向不翻转 | `observed_sample_facts.residual_opportunity_survival_median_blocks`（当前 `null`） | 需要 `tools/shadow/sensitivity.py` 的多延迟重判结果 |
| 4. C6 offset 校准通过（对齐率 ≥99%） | 影响整个判定的可信度前提，不直接对应某个字段，但缺了它，上面所有数字的时间戳精度都不可信 | — |
| 5. Governor M3 修复完成；ArbExecutorV1 第三方审计或用户书面接受风险；ArbPlan builder 实现并跑通 | `not_authorized` 列表（signing/broadcasting/deployment） | 这条不是"证据"门槛，是"能力就绪"门槛——即使证据都齐了，`not_authorized` 列表要真正解除，仍然需要用户显式授权，不会因为数据好看就自动解除 |

**当前状态**（详见 `docs/HANDOVER_CN.md` §8）：Governor 与 ArbPlan builder 已完成；ArbExecutorV1 第三方审计、Signer/Submitter 真实实现、限额书面批准三项仍缺失。第 1–4 项证据类门槛，取决于 S1–S3 三个会话实际跑出来的数据，本文件写作时（2026-09-27）**尚未产生**。

## 4. 谁来更新 `DECISION_GATE.json`，以及不应该做什么

- **不应该**：因为 R14–R19 修了很多 bug、加了很多功能，就把 `implementation_status`/`verdict` 手动改成看起来更乐观的值。判词只能由重新走一遍 §0 的评估方法论（真实闭环报价重算、样本抽样概率、incumbent 利润验证）的人来改，且必须附带新的 `observed_sample_facts`。
- **应该**：S1–S3 跑完后，由主脑或指定的审计角色，依据新产出的 `sensitivity.json`/`daily_report.json`（见 `reports/r18/<日期>/`）重新走一遍评估，更新 `evaluated_at_utc`、`baseline`（应指向新的 commit）、`observed_sample_facts` 与 `verdict`，并且明确写出新判词依据的是哪几个会话目录。
- **`rule` 字段的约束继续有效**："Missing measurements stay null; scenario assumptions cannot be substituted for observed results."——S1–S3 的数据如果不完整，宁可继续留 `null`，不要用假设值垫上。

## 2026-10-11 05:25Z 操作状态更正

一级裁决：旧交接中“wsNET自10/9起0笔”“Ohio feed被重置”“封禁至10/15”均标为过时，不能推导当前流量或连接状态。DECISION_GATE仅追加此历史状态说明，未重算或改变经济判词，也未授予真钱权限。R045停止、R044F暂缓、G允许完成后待命；新优先级为L-B只读观测。
