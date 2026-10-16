# T438/T436 POSTHOC-lite 独立审查与复现报告

- **审计者模型 / 真实PID**: `gemini-3.8-flash (effort: high)` | 真实PID: `15152` (dispatch.actual_pid)
- **任务性质**: 同档第2次非作者独立重试审查 | 原作者: `luna93998` (已退出) | 0 RPC / 0 外连
- **R2 源码哈希**: `f304305802cebd02181b0f72c140d993accc62475b2b93077c2917ede7e14db2` (`posthoc_lite_t432.py`)

## 核心审计结论 (Verdicts)
1. **组件实现结论: `ACCEPT`**
   - 80 项清单 SHA256 校验 80/80 完全匹配 (0 mismatch)；
   - 复跑 R2 20 测试及旧 14 测试全部通过 (exitcode=0)，离线回放 7105 行 exitcode=0；
   - 根三反例已彻底修复：`minProfit` 2e13 单字替换为 1 且前缀后缀及 legs 完全未动；3S+3U 主成功率精确为 3/6=50.0% (FAIL)；3S 保留 n=3 (PASS，标明实数无置信声明)；0 分母判定 UNKNOWN，分母完整保留；
   - Solidity ABI 深度核验：`executeArbN` selector `0xac832dd5`，Leg poolKey 偏移 256，minProfit 偏移 132，绑定 OWNER/TARGET/WETH/N-1 严格，fail-closed 完整；eth_call 无日志不伪利润，simulate 不替代 eth_call。
2. **交易前置准入结论: `BLOCKED`**
   - 真实 7105 行输入中 `would_send=0`，实际成功率为 UNKNOWN (分母=0)，不得声称真实成功率≥70%；
   - 历史空代码 0x 风险已在原件复现并生成反例 `HISTORICAL-EMPTY-CODE-COUNTEREXAMPLE.json`：工具自带保证为 NONE，仅赖生产者时间窗保证，需一级增加部署块/getCode 约束；
   - 缺少本地 `frozen_encoder_module`（源在 AMD /data2），结构化输入无法重构，严禁直接放行交易。

## 测试与离线复跑统计
| 项目 | 期望 | 实际 | 状态 |
|---|---|---|---|
| 80 清单 SHA 校验 | 80 match | 80 match (0 mismatch) | PASS |
| R2 单元测试 | 20 ran, 20 ok | 20 ran, 20 ok (rc=0) | PASS |
| 归谍 14 单元测试 | 14 ran, 14 ok | 14 ran, 14 ok (rc=0) | PASS |
| 真实日志输入行数 | 7105 行 | 7105 行 (0 would_send, 0 RPC) | PASS |
| 离线回放决策 | UNKNOWN | UNKNOWN (denominator=0) | PASS |
| 根三反例已修验证 | 3/6=50%, 3/3=100%, 0/0=UNK | 精确符合规格数字 | PASS |

## 交付原件列表
- `review.json`: 完整机器可读审计结果与两级结论；
- `SPOT-CHECK-TABLE.{json,md}`: 真实输入第 1、2、3 行逐字段抽核分析；
- `HISTORICAL-EMPTY-CODE-COUNTEREXAMPLE.json`: 历史无代码 0x 漏洞复现用例与方案；
- `unit-tests-20.*`, `unit-tests-14.*`, `offline-run.*`: 原始 stdout/stderr/exitcode；
- `SOURCE-MANIFEST.json`, `LIMITATIONS.md`: 完整原件哈希与审计局限性说明。
