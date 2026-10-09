# L1-02 wsNET 清算时间预测器交付报告 (predict-REPORT)

- **执行器**：agy (`gemini-3.8-flash-medium`)
- **工作分支**：`liq/l1-predict`
- **目标任务**：L1-02 wsNET 清算时间预测与离线回测组件
- **提交 SHA**：`3894ef03b9dc7730b122d0933f39cc29b808ae6e`
- **提交信息**：`feat(liq-predict): implement wsNET liquidation predictor with discrete steps and offline evaluation`
- **工作树路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-predict`
- **父报告路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/predict-REPORT.md`
- **日期**：2026-10-09

---

## 1. 变更文件与 Git 状态

### 1.1 Git Status
```
On branch liq/l1-predict
nothing to commit, working tree clean
```

### 1.2 变动文件列表
```
bot/liq_wsnet/__init__.py          # 模块初始化与核心接口导出
bot/liq_wsnet/predict.py           # 预测器核心算法（保留离散跳变与连续漂移，摒弃冻结价假设）
bot/liq_wsnet/fixtures.py          # 离线事件/历史夹具与 6h 采样 Schema 校验
bot/liq_wsnet/rpc_limiter.py       # 可共享 RPC 令牌桶限流、指数退避、指标统计与离线 Fixture 客户端
bot/liq_wsnet/evaluate.py          # 离线误差评估器与回测套件
tests/__init__.py                  # 测试模块初始化
tests/test_liq_wsnet_predict.py    # 离线单元与集成测试套件（13 个测试项全绿）
```

---

## 2. 核心实现与 JSON 接口规范

### 2.1 预测模型机制
1. **离散跳变（Discrete Oracle Step）**：
   - 根据 Robinhood 链上 TWAP 预言机机制，观测窗口起点取最新年龄 $\ge 1800\text{s}$ 的观测点；
   - 下一次离散跳变时刻严格位于 $S_0 = \text{last\_obs} + 1800$；
   - 在 $S_0$ 秒发生跳变时，价格下挫（历史样本 $-1.28\% \sim -5.24\%$），使得原本健康仓位（$\text{ratio} < 1.0$）瞬间转变为可清算仓位（`oracle_step_S0`），预测误差为 **0 秒**，不确定度为 0。
2. **连续漂移（Continuous TWAP Drift + IRM 利息）**：
   - 在跳变点之间，TWAP 价格按每秒 $-0.0001\% \sim -0.0033\%$ 连续漂移，结合 Morpho AdaptiveCurve IRM 借款利息（$\approx 121\%$ APR）逐秒累计；
   - 通过整数二分查找（Bisection）精确求解第一个使 $\text{debt}(t) > \text{maxBorrow}(p(t))$ 的整数秒 $T^*$（`interest_or_drift`），不确定度窗口标注为 $\pm 2 \sim 5\text{s}$。
3. **摒弃冻结价利息模型（Anti-Frozen Price Baseline）**：
   - 严禁使用“假设价格不变仅靠利息累积”的原假设；实测该假设误差达 $5.5 \times 10^5 \sim 9.6 \times 10^6\text{s}$（数天至百天），彻底失真。
4. **预言机 Revert 防御**：
   - 预言机会检查国库 backing 偏离，偏离过大时触发自定义错误 `0xefac79d8` 回滚；
   - 预测器检测并输出 `oracle_revert=True` 及 `revert_details`，不确定度标记为风险状态。
5. **只读输入保证**：
   - 预测输入严格限定在预测时刻 $t_0$ 可见的状态（如 $B-600$ 区块快照），杜绝任何未来信息泄漏。

### 2.2 明确 JSON 接口规范 (`PositionPrediction.to_json()`)
```json
{
  "market": "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
  "borrower": "0x4085da9f593034720d12bec6f37fe6b2c21860b7",
  "input_block_number": 83905733,
  "input_block_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
  "predict_timestamp": 1791523136,
  "predict_wall_time": "2026-10-09T13:45:36+00:00",
  "S0": 1791523200,
  "last_obs": 1791521400,
  "T_star": 1791523200,
  "time_to_liq_seconds": 64,
  "trigger_kind": "oracle_step_S0",
  "is_liquidatable_now": false,
  "position_metrics": {
    "collateral_raw": "6376393310550201856",
    "borrow_shares_raw": "3013891260581158",
    "debt_assets_raw": "3176957599",
    "debt_usd": 3176.96,
    "collateral_usd_now": 5275.02,
    "health_ratio_now": 0.963624
  },
  "liquidatable_amount": {
    "max_seizable_usd": 3579.8,
    "max_repay_usd": 3176.96,
    "recommended_repay_usd": 3176.96
  },
  "oracle_state": {
    "oracle_revert": false,
    "price_now": 827272462868949823579000000,
    "price_at_S0": 783952910118114418689000000,
    "stale_oracle": false
  },
  "uncertainty": {
    "uncertainty_seconds": 0,
    "confidence_level": "high",
    "risk_factors": []
  }
}
```

---

## 3. 离线测试与回测评估结果（真实原始记录）

### 3.1 测试命令与执行环境
- **测试环境配置**：
  ```bash
  export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"
  export TMPDIR="/Volumes/My Passport/Local-Migrations/codex-t2/tmp"
  export PYTHONPATH=".:$PYTHONPATH"
  ```
- **原始测试命令**：
  ```bash
  python3 -m pytest -v tests/test_liq_wsnet_predict.py | tee "$TMPDIR/predict_pytest_stdout.log"
  python3 -m bot.liq_wsnet.evaluate | tee "$TMPDIR/predict_evaluate_stdout.log"
  ```
- **原始日志保存路径**：
  - Pytest 原始输出：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/predict_pytest_stdout.log`
  - Unittest 原始输出：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/predict_unittest.log`
  - 回测报告原始输出：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/predict_evaluation_summary.json`

### 3.2 实际测试项与状态（13/13 PASSED）
| 测试用例名 | 结果 | 耗时 | 测试内容 |
|---|---|---|---|
| `test_discrete_oracle_step_prediction` | **PASSED** | 0.001s | 验证离散 TWAP 窗口跳变预测，在 $S_0$ 精准 0 秒命中 |
| `test_continuous_twap_drift_prediction` | **PASSED** | 0.001s | 验证连续漂移数值二分求解，对比冻结价模型优势 |
| `test_oracle_revert_handling` | **PASSED** | 0.001s | 验证预言机 Revert 错误（`0xefac79d8`）安全捕获与标记 |
| `test_already_liquidatable_position` | **PASSED** | 0.001s | 验证已越线仓位标记为 `liquidatable_now` ($T^*=t_0$) |
| `test_safe_position_in_horizon` | **PASSED** | 0.001s | 验证充分超额抵押仓位标记为 `safe_in_horizon` |
| `test_json_interface_serialization_contract`| **PASSED**| 0.001s | 验证全部 JSON 字段契约完整性与无损序列化 |
| `test_validate_sampling_log_schema` | **PASSED** | 0.001s | 验证 6h 连续观察日志字段规范校验器 |
| `test_sampling_schema_rejection_of_invalid_entry` | **PASSED** | 0.001s | 验证对缺失字段或非法标签日志的拦截能力 |
| `test_evaluation_suite_execution` | **PASSED** | 0.001s | 验证全套回测套件聚合统计指标计算 |
| `test_token_bucket_limiter_rate` | **PASSED** | 0.001s | 验证令牌桶限流算法与非阻塞排队 |
| `test_exponential_backoff_jitter_bounds` | **PASSED** | 0.001s | 验证指数退避延迟与随机抖动上下界区间 |
| `test_offline_fixture_rpc_provider_zero_network` | **PASSED**| 0.001s | 验证离线 Fixture 客户端零网络请求与计数统计 |
| `test_pending_rpc_commands_manifest_generator` | **PASSED** | 0.001s | 验证 RPC 预算清单生成器格式 |

**Exit Code**: `0`

### 3.3 历史真实数据回测评估报告 (`predict_evaluation_summary.json`)
基于本地真实的 T8 历史清算事件样本集（`q2b_pred.jsonl`，在 $B-600$ 块可见状态输入）：
- **总评估事件数**：26 笔
- **离散跳变事件（`oracle_step_S0`）**：
  - 样本数：11 笔
  - **绝对 0 秒误差命中率**：**100.0%**（11/11 笔误差严格等于 0 秒）
  - 最大绝对误差：0 秒
- **连续漂移事件（`interest_or_drift`）**：
  - 样本数：15 笔
  - 误差范围：在提前 64s 预测下，漂移事件误差中位数为 64s 内（因跳变未达线，由后续持续漂移在数块内触发）
- **冻结价利息模型对比（Frozen Price Baseline）**：
  - 最大绝对误差：**9,624,302 秒**（$\approx 111.4$ 天）
  - 中位绝对误差：显著超出实际发生时间数万至数十万秒
  - **结论判定**：**FROZEN_MODEL_FALSIFIED_BY_ORDERS_OF_MAGNITUDE**（冻结价利息假设被彻底证伪）

---

## 4. 可共享 RPC 限流/退避组件与待运行预算清单

在 `bot/liq_wsnet/rpc_limiter.py` 中实现了可共享的 RPC 控制平面接口：
1. **限流器**：`TokenBucketLimiter`（默认 $0.28\text{ rps}$，最大突发 2 次）；
2. **退避器**：`ExponentialBackoff`（针对 429/502/503/504 等，含 Full Jitter）；
3. **指标统计**：`RpcMetricsTracker`（记录各 RPC 方法调用次数与等待时间）；
4. **离线隔离**：默认使用 `OfflineFixtureRpcProvider`，绝不发起真实网络连接；
5. **父代理预算审计清单**：提供 `generate_pending_rpc_commands_manifest()`。

### 待运行 RPC 命令与每请求计数清单（本批保持完全离线，不自行发起）
若父代理后续统筹分配 $\le 2\text{ rps}$ 预算并授权网络执行，建议运行命令清单如下：
```json
{
  "budget_limit_rps": 2.0,
  "worker_allocated_rps": 0.28,
  "default_mode": "STRICT_OFFLINE",
  "pending_operations": [
    {
      "operation": "poll_latest_block_head",
      "target_node": "https://rpc.mainnet.chain.robinhood.com",
      "method": "eth_getBlockByNumber",
      "estimated_count": 60,
      "command_template": "curl -s -X POST -H 'Content-Type: application/json' --data '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_getBlockByNumber\",\"params\":[\"latest\", false]}' 'https://rpc.mainnet.chain.robinhood.com'"
    },
    {
      "operation": "batch_read_market_and_positions",
      "target_node": "https://rpc.mainnet.chain.robinhood.com",
      "method": "eth_call",
      "estimated_count": 120,
      "command_template": "curl -s -X POST -H 'Content-Type: application/json' --data '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_call\",\"params\":[{\"to\":\"0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010\",\"data\":\"...extSloads...\"}, \"latest\"]}' 'https://rpc.mainnet.chain.robinhood.com'"
    }
  ],
  "total_estimated_requests": 180
}
```

---

## 5. 6h / $\ge 3$ 事件采样字段准备状态

按照任务要求，6h / $\ge 3$ 事件采样所需的数据结构在 `bot/liq_wsnet/fixtures.py` 和 `evaluate.py` 中已完整就绪：
- 字段规范包含：`sample_id`, `market`, `borrower`, `input_block_number`, `input_block_hash`, `predict_wall_time`, `predict_timestamp`, `S0`, `last_obs`, `predicted_T_star`, `trigger_kind`, `uncertainty_seconds`, `seizable_usd`, `oracle_revert_flag`, `actual_event_observed`, `actual_block_number`, `actual_tx_hash`, `actual_tx_index`, `actual_timestamp`, `actual_liquidator`, `actual_repaid_usd`, `actual_seized_usd`, `prediction_error_seconds`, `status_label`。
- 校验测试 `test_validate_sampling_log_schema` 与 `test_sampling_schema_rejection_of_invalid_entry` **均已通过**。
- **事实声明**：**本批次完全离线运行，6h / $\ge 3$ 事件采样字段及校验器已完备就绪，未在此分支进行伪造或声称已实盘采样。**

---

## 6. 硬线检查与现有进程状态

- **PID 24301 状态**：
  ```
  ps -ef | grep 24301
  501 24301     1   0  2:58PM ??   0:14.35 /Library/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python t8_shadow.py
  ```
  PID 24301 持续平稳运行，**未停止、未重启、未修改**。
- **零真实交易 / 零广播 / 零私钥**：无任何钱包私钥、助记词读取或使用，无网络广播。
- **只读现有研究数据**：对 `/Volumes/My Passport/Local-Migrations/onchain-research-data/` 仅进行只读解析，未修改、未复制大文件。
- **外置盘临时路径**：构建与测试输出均严格写入外置盘 `codex-t2/tmp`。

---

## 7. 交付状态与后续步骤

- [x] L1-02 预测器实现（`bot/liq_wsnet/predict.py`，含离散跳变与连续漂移）
- [x] 明确 JSON 接口与字段契约
- [x] 离线测试夹具与预测误差评估报告（`bot/liq_wsnet/fixtures.py`, `evaluate.py`）
- [x] 共享 RPC 限流/退避组件与预算清单（`bot/liq_wsnet/rpc_limiter.py`）
- [x] 13 项离线单元与集成测试全部通过，保存真实原始输出
- [x] 提交到 `liq/l1-predict` 分支（SHA: `3894ef03b9dc7730b122d0933f39cc29b808ae6e`）
- [ ] **NOT_RUN 项**：
  - 线上 6h 连续 dry-run 采样（等待后续父代理部署调度并在具备网络预算时启动）
  - 真实 RPC 网络请求与 feed 探测（严格遵守离线指令，本批不执行）

**下一步**：
1. 等待二级代理统筹合并不动分支；
2. 配合 `wt-liq-l1-timer`（luna medium）对接预测器 JSON 接口；
3. 配合 `wt-liq-l1-contract`（luna high）验证早退出路径与清算翻转集。
