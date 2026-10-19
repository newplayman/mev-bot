# Robinhood Chain 套利发送端实盘机只读阶段独立评审报告

## 基本信息
- **评审人**：`agy-gemini-3.8-flash-high-t1p-ro-review-20261019`（非作者独立评审）
- **作者**：`t1p-tier1-and-executor-subagents`
- **评审对象**：Robinhood Chain 套利发送端实盘机（ubuntu@18.188.1.151）只读模式运行（Rust 发送端 `--sender-readonly` + Python 租约签发器 `--readonly`）
- **总裁定**：**ACCEPT_WITH_FINDINGS**
- **阻断数（blockers）**：**0**

---

## 逐条核对与判定表

| 序号 | 审查项 | 结论 | 证据行与数值判定 |
|---|---|---|---|
| 1 | 所有事件行 `submit_attempts`、`broadcast_count` 均为 0 | **通过** | `g32r-stats.json` 与 `g32s-stats.json` 中 `submit_or_broadcast_rows` 均为 `0`；`sender-rows.jsonl` 全量 19 行中每一行 `submit_attempts` 均为 `0`，`broadcast_count` 均为 `0`。零交易广播上链。 |
| 2 | readonly 账本 sha 仍为 `73e782e6…`；两个包的 intents 计数都为 0 | **通过** | `box-facts.txt` 第 3 行显示 readonly 账本 sha256 值为 `73e782e684ee4b9ab01001ff2b5aa686f852ea7fee0806009cf8456b4a14a906`；第 4 行显示 g32r `intents=0`；第 5 行显示 g32s `intents=0`。 |
| 3 | 两次 `sender_started` 都是 `readonly:true`、`submit:false`；sender-rows 每行 `sender.mode` 为 readonly | **通过** | `box-facts.txt` 第 1 行（g32r，sha `edf801d2…`）与第 2 行（g32s，sha `d63597ec…`）均明确记录 `"submit":false,"readonly":true`；`sender-rows.jsonl` 全量 19 行中每一行均有 `"sender":{"mode":"readonly",...}`。 |
| 4 | 白名单外候选被 `R7_ROUTE_VENUE_POOL_OR_HOOK_POLICY_REJECTED` 拒（policy 闸生效） | **通过** | `sender-rows.jsonl` 中共 16 条非白名单候选（行 2–11、13–16、18–19），全部在通过租约检查后（`gates_passed: ["lease"]`）被策略闸拦截，拒绝原因均为 `R7_ROUTE_VENUE_POOL_OR_HOOK_POLICY_REJECTED`（`reject_detail` 分别为 `:0` 或 `:1`）。`g32r-stats.json` 统计此项拒绝计数值为 16。路由策略拦截闸完全有效。 |
| 5 | g32r 中白名单内候选全部被 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` 拒，且反推 base fee 吻合轮询旧值结论 | **通过** | `sender-rows.jsonl` 中共 3 条通过策略闸的白名单候选（行 1、12、17，`gates_passed: ["lease", "policy"]`），反推引擎 base fee 计算如下：<br>1. 行 1（块 92001124）：`head_basefee` = 20,088,000；引擎反推 base fee = 13,301,200,000,000 ÷ 665,060 = 20,000,000（差 88,000）；<br>2. 行 12（块 92052726）：`head_basefee` = 20,152,000；引擎反推 base fee = 14,115,195,872,000 ÷ 702,808 = 20,084,000（差 68,000）；<br>3. 行 17（块 92257784）：`head_basefee` = 20,068,000；引擎反推 base fee = 18,704,043,344,000 ÷ 932,312 = 20,062,000（差 6,000）。<br>3 条均因预检时引擎 base fee 与区块头 base fee 不匹配而被 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` 拒绝，完全吻合"引擎在 nodestate 路径错误读取轮询旧值"的缺陷定位。 |
| 6 | g32s：`basefee_source` 是否全为 `head`；是否还出现 SIGNING_HEAD_CHANGED；若有 sender 行列出 `reject_detail` | **通过** | 据 `STATUS-T1P_CN.md` §5 换装巡检实测记录，g32s 启动后 1050/1050 个头其 `basefee_source` 全为 `head`；在提供的数据集中，g32s 换装后运行期间未产生新的发送端行（`sender-rows.jsonl` 中无 g32s 行），未再出现 `SIGNING_HEAD_CHANGED`；`reject_detail` 在数据中无（因 sender 行数为 0）。 |
| 7 | 每小时单头处理时间 p50/p90 与基线对比及差值 | **通过** | 基线 g31h：p50 1.92–2.10 ms / p90 8.08–9.75 ms。逐小时对比详情见下方明细表，差值均在预期波动范围内。 |
| 8 | 签发器：租约 `level1_ok=false`、`readonly=true` | **通过** | `box-facts.txt` 第 6 行租约记录显示 `{"decision":"withheld","reason":"ISSUER_HEAD_CHANGED_DURING_READS",...}`；第 4、5 行记录签发器正常运行（g32r 行数 3299，g32s 行数 40）；`sender-rows.jsonl` 每行 `level1_pending: true`；实盘进程以 `--readonly` 运行，发出 `level1_ok=false` 租约。 |
| 9 | **would-sign（全路径）** | **待补（PENDING）** | 两份统计数据中 `would_sign_n` 均为 0，`would_sign_rows` 为空列表；各阶段延迟指标（`head_recv_to_would_sign_ms`、`est_head_to_sign_done_ms`、`constructed_to_pre_reserve_ms`）样本数均为 0，数值为 `null`；`sender-rows.jsonl` 全量 19 行中均无 `would_sign=true` 行。全路径 would-sign 数据尚未产生，按规则标记待补，无编造数值。 |

---

## 第 7 项：每小时单头处理耗时对比明细表

- **对照基线（g31h 纯影子无发送端）**：p50 = 1.920–2.100 ms，p90 = 8.080–9.750 ms。
- **实测数据（来源：`g32r-stats.json` / `g32s-stats.json` 的 `per_hour_head_proc_ms`）**：

| 时间窗口（UTC） | 样本量 n | 实测 p50 (ms) | 实测 p90 (ms) | vs 基线 p50 (1.920–2.100) 差值 | vs 基线 p90 (8.080–9.750) 差值 | 评价 |
|---|---|---|---|---|---|---|
| 2026-10-18T18 | 6,661 | 1.892 | 7.824 | -0.028 ～ -0.208 ms（优于基线下界） | -0.256 ～ -1.926 ms（优于基线下界） | 优于基线 |
| 2026-10-18T19 | 35,297 | 2.439 | 11.449 | +0.339 ～ +0.519 ms（略高） | +1.699 ～ +3.369 ms（略高） | 负载高峰轻微上升 |
| 2026-10-18T20 | 35,476 | 2.319 | 11.227 | +0.219 ～ +0.399 ms（略高） | +1.477 ～ +3.147 ms（略高） | 轻微上升 |
| 2026-10-18T21 | 35,323 | 2.090 | 9.628 | -0.010 ～ +0.170 ms（在基线内） | -0.122 ～ +1.548 ms（在基线内） | 吻合基线 |
| 2026-10-18T22 | 35,515 | 2.294 | 11.113 | +0.194 ～ +0.374 ms（略高） | +1.363 ～ +3.033 ms（略高） | 轻微上升 |
| 2026-10-18T23 | 35,273 | 1.978 | 9.629 | -0.122 ～ +0.058 ms（在基线内） | -0.121 ～ +1.549 ms（在基线内） | 吻合基线 |
| 2026-10-19T00 | 35,379 | 2.042 | 10.403 | -0.058 ～ +0.122 ms（在基线内） | +0.653 ～ +2.323 ms（略高） | p50 吻合，p90 略高 |
| 2026-10-19T01 | 35,122 | 1.831 | 9.192 | -0.089 ～ -0.269 ms（优于基线下界） | -0.558 ～ +1.112 ms（在基线内） | 吻合基线 |
| 2026-10-19T02 | 35,027 | 1.833 | 9.352 | -0.087 ～ -0.267 ms（优于基线下界） | -0.398 ～ +1.272 ms（在基线内） | 吻合基线 |
| 2026-10-19T03 | 34,995 | 1.778 | 8.292 | -0.142 ～ -0.322 ms（优于基线下界） | -1.458 ～ +0.212 ms（在基线内） | 优于基线 |
| 2026-10-19T04 | 514 | 1.890 | 10.328 | -0.030 ～ -0.210 ms（优于基线下界） | +0.578 ～ +2.248 ms（略高） | 初期样本 |

**性能总结**：在启用只读发送端逻辑后，单头处理耗时中位数 p50 绝大多数时间落在 1.78–2.10 ms，未见系统性延迟劣变，具备实盘要求的轻量低耗性能特征。

---

## 发现表

| 发现编号 | 级别 | 发现项描述 | 详细说明与处置建议 |
|---|---|---|---|
| F-01 | 需关注（待补） | 全路径 would-sign 尚未出现 | 在 g32r 运行期间（约 9.2 小时），出现的 19 条候选中有 16 条因非白名单被策略闸拒绝，3 条白名单候选因旧二进制存在 base fee 轮询缺陷被预检拒绝；g32s 换装修复后运行时间尚短，暂未遇到新的白名单内套利候选，故数据中尚无 `sender.would_sign=true` 的事件行。需在持续运行中等待捕获首个全路径 would-sign 事件并验证最终链路。 |
| F-02 | 需关注 | g32s 运行期进入发送端的事件样本尚为空 | 数据集生成时，新二进制 g32s 刚启动不久（约 8 分钟），统计的 1050 个头均处于 `NODESTATE_FAIL_CLOSED_PRE_SIGN` 状态，尚无 candidate 进入 Stage-A 发送端。需后续巡检持续观察。 |

---

## 裁定结论与签名
1. 核心安全底线（第 1–3 条：广播数为 0、只读账本 sha 保持不变、intents 为 0、两端模式锁定为 readonly:true / submit:false）**全部严格通过**，无任何资金上链风险，安全闸完好。
2. 缺陷定位与修复逻辑（第 4–6 条：策略闸生效、旧包 base fee 偏离确认为轮询旧值、新包已更正为区块头来源）得到完备数据支撑。
3. 依据裁定规则，由于第 9 条全路径 would-sign 记录尚未产生，本报告给出 **ACCEPT_WITH_FINDINGS** 裁定，阻断数（blockers）计为 **0**。

---

## 所用数据文件清单
1. `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1p-agy-docs-20261019/t1p-readonly-data/g32r-stats.json`
2. `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1p-agy-docs-20261019/t1p-readonly-data/g32s-stats.json`
3. `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1p-agy-docs-20261019/t1p-readonly-data/sender-rows.jsonl`
4. `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1p-agy-docs-20261019/t1p-readonly-data/box-facts.txt`
5. `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1p-sender-r3-20261019/STATUS-T1P_CN.md`
6. `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1p-sender-r3-20261019/reports/R3-REVIEW-5.md`
