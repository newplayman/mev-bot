# T007 敏感性诊断计划规格与源码考证报告 (DIAGNOSTIC_BPS1_NET001)

## 1. 模块定位与执行纪律

本报告针对 **T-007 影子输入变体之敏感性诊断计划**（Variant: `DIAGNOSTIC_BPS1_NET001`），配套生成与核验脚本为 `ops/tri3/t007_diagnostic_plan.py`，单元测试套件为 `test_t007_diagnostic_plan.py`。其设计与实现恪守最高等级的执行纪律与事实准则：

1. **结论由变量动态拼装，禁止预先写死任何结论性句子**：
   - 脚本中绝无硬编码的“测试通过”或“符合预期”结论。所有最终判定均依据授权修改字段数、未授权篡改计数、哈希比对结果及退化指标计数进行变量拼接。
   - 明确秉持「结论为负是完全可接受、甚至预期的科学结果，严禁粉饰」。
2. **禁止用形容词替代计算**：
   - 严禁出现空泛的“一致 / 印证 / 接近 / 优于 / 充裕 / 稳健”。
   - 所有指标必须提供确切的基准值、诊断值、算术差值（$\Delta = D - B$）及相对变化率；若因缺乏数据或未接线导致无法换算，明确注明「无法折算，原因是 X」。
3. **判据退化自动发现与隔离**：
   - 任何涉及除法或率值计算的步骤，若分母绝对值 $< 10^{-12}$ 或样本量 $n < 5$，系统显式标记为 `DEGENERATE`，并自动从总裁决中剥离，绝不混入整体判定。
4. **离线只读与安全沙箱约束**：
   - 全程离线前台执行（FOREGROUND ONLY），无网络、无 RPC、无 SSH、无 HTTP、无浏览器。
   - 严禁删除任何文件（严禁 `unlink` / `rm` / `rmtree`，测试夹具通过 `mkdtemp` 存放在外部 TMPDIR 并严格保留）。
   - 严禁触碰钱包、私钥、资金、签名及生产控制脚本（如 `RH_LIVE_ARMED`, `LIVE_STOP`, `~/rh`）。仅产出公开配置文件与清单，绝不篡改共享运行时。

---

## 2. 证据源与冻结哈希清单 (Source & Evidence Manifest)

诊断计划基于以下冻结归档与基准输入构建：

| 证据项类别 | 绝对路径 / 标识符 | 预定 / 实测 SHA-256 哈希 | 状态核验 |
|---|---|---|---|
| **原始基准配置** (`plan_config.json`) | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | **MATCH** (精确吻合) |
| **冻结节点源码归档** (`node-source-*.tar.gz`) | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` | `317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3` | **MATCH** (精确吻合) |
| **冻结归档清单** (`*-manifest.json`) | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939-manifest.json` | `82e39fcf6cf530ebebf5f27456472f65f68afa4217bc9c873a91f9ec1e1b00bc` (gate_script) | 关联 Commit: `9c6884f0f1c923ffa84c197da8913b9856125939` |
| **新生成诊断配置** (`plan_config.diagnostic_bps1_net001.json`) | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007e_diagnosticplan/plan_config.diagnostic_bps1_net001.json` | `6a1f241c5fb5ef1dd3353d9de0e869d0e8cfd5d0d7db4636001debdb42b2bba1` | 确定性字节，纯净变更 |
| **新生成清单文档** (`diagnostic_plan_manifest.json`) | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007e_diagnosticplan/diagnostic_plan_manifest.json` | 动态记录上述哈希与修改范围 | 确定性输出 |

---

## 3. 源码机制深度拆解与映射 (Source Spans & Mechanism Analysis)

依据冻结源码包 `9c6884f0f1c923ffa84c197da8913b9856125939`，对 `min_effective_excess_bps` 与 `target_net_usd` 两个阈值的作用机制与代码路径进行精确考证：

### 3.1 阈值一：`min_effective_excess_bps`（准入门槛 / Candidate Floor）

- **归属模块与代码行**：
  1. `rh_replay/src/pipeline.rs`（第 2804–2820 行）：
     ```rust
     let eff_hurdle = if let (Some(f1), Some(f2)) = (quote.fee_pips_leg1, quote.fee_pips_leg2) {
         (f1 as f64 + f2 as f64) / 100.0
     } else {
         sig.hurdle_bps
     };
     let eff_excess = sig.gap_bps - eff_hurdle;
     if self.cfg.min_effective_excess_bps > 0.0 && eff_excess < self.cfg.min_effective_excess_bps {
         let est_val = serialize_estimate_result(Some(&res), None);
         let mut rs = ReplaySignal::new(sig, "order".to_string(), Some(est_val), None);
         // 赋时序打点...
         return Some(SignalOutcome::Evaluated(rs));
     }
     ```
  2. `rh_plan/src/plan.rs`（第 384–400 行）：
     ```rust
     let excess_bps = order.get("excess_bps").and_then(|v| v.as_f64());
     if cfg.min_effective_excess_bps > 0.0 {
         match excess_bps {
             Some(ex) if ex >= cfg.min_effective_excess_bps => {}
             _ => {
                 return Err(PlanRefusal {
                     code: PlanRejectCode::MinEffectiveExcess,
                     detail: format!("excess_bps {:?} < min_effective_excess_bps {}", excess_bps, cfg.min_effective_excess_bps),
                 });
             }
         }
     }
     ```
- **核心作用机理**：
  - `eff_excess`（有效超额基点）定义为套利两腿价差减去双边兑换费率成本：$\text{eff\_excess} = \text{gap\_bps} - \text{eff\_hurdle}$。
  - 在 `rh_replay`（以及实时 hotpath pipeline）的后置门禁（post-gates）阶段，若 `eff_excess < min_effective_excess_bps`，该信号被截断并直接返回 `SignalOutcome::Evaluated`，**不会成为 `OrderCandidateInputs`**。因此，该参数直接决定了**上游候选信号池的准入底限（Candidate Floor）**。
  - 在 `rh_plan` 的计划构建阶段，再次校验 `excess_bps >= min_effective_excess_bps`，构成二级安全防线。

### 3.2 阈值二：`target_net_usd`（执行保底 / Executor minProfit）

- **归属模块与代码行**：
  1. `rh_plan/src/math.rs`（第 86–130 行）：
     ```rust
     // required_usd = gas_cost_usd_est * gas_buffer + tax_cost_usd + target_net_usd
     let required_usd = &f_gas_cost_usd_est * &f_gas_buffer + &f_tax_cost + &f_target_net;
     // 换算为原生报价代币单位并向上取整 (ceiling)
     let required_quote = (&required_usd / &f_quote_usd) * &BigRational::from_integer(ten_pow);
     let min_profit_raw = iceil_rational(&required_quote)?;
     ```
  2. `rh_plan/src/plan.rs`（第 374–382 行）：
     ```rust
     if est_gross_raw < min_profit_raw {
         return Err(PlanRefusal {
             code: PlanRejectCode::PlanMinProfitUnreachable,
             detail: format!("estimated gross {} < required minProfit {}", est_gross_raw, min_profit_raw),
         });
     }
     ```
  3. `rh_engine/src/order_adapter.rs`（第 127–136 行）：
     在把候选订单适配转换为发送层 `SubmitInput` 时，使用 `cfg.target_net_usd` 调用 `compute_gross_min_profit` 重新校验并产出 `min_profit_raw`。
  4. 链上执行器合约 (`contracts` / `rh_submit`)：
     `min_profit_raw` 直接映射为链上合约执行方法中的入参 `minProfit`。链上执行时，若最终结算利润小于 `minProfit`，合约立即触发 `revert`，防止产生资金亏损。
- **核心作用机理**：
  - `target_net_usd` 是策略在全额覆盖缓冲预估 Gas 费（$\text{gas\_cost} \times \text{gas\_buffer}$）与代币税费后，**要求获得的最低纯净美元收益**。
  - 该值直接通过数学公式转化为链上执行保底底线 `minProfit`。它在链下计划构建时作为可行性门禁（拒绝毛利不足的订单），并在链上作为最终交易回滚的硬约束。

### 3.3 两大阈值对比分析总结

| 维度 | `min_effective_excess_bps` | `target_net_usd` |
|---|---|---|
| **物理量纲** | 无量纲相对比率（基点，$\text{bps} = 10^{-4}$） | 美元绝对金额（$\text{USD}$） |
| **生效层级** | 上游管道后置门禁（Pipeline Post-Gates）与计划构建门禁 | 数学测算引擎（Math Engine）与链上合约执行器（Contract Executor） |
| **主要定位** | **Candidate Floor（候选生成门槛）** | **Executor minProfit（链上执行底限）** |
| **调低影响** | 允许微弱超额信号（$[1.0, 3.0)\text{ bps}$）通过并生成候选 | 降低要求的毛利覆盖门槛，下调发往链上的最低防亏损利润底限 |

---

## 4. 诊断方案变更明细与 Diff 断言

### 4.1 变更字段数值对比与算术核验

在基准 `plan_config.json`（25 行，797 字节，SHA: `bde4fd80...`）基础上，本次变更**仅且仅允许修改以下两项数值**：

| 配置字段 | 基准配置值 (Baseline) | 诊断方案值 (Diagnostic) | 算术差值 ($\Delta = D - B$) | 相对变化率 | 变更性质与授权状态 |
|---|---|---|---|---|---|
| `min_effective_excess_bps` | `3.0` | `1.0` | `-2.0` | `-66.6667%` | 授权修改（Candidate Floor 放宽） |
| `target_net_usd` | `0.03` | `0.01` | `-0.02` | `-66.6667%` | 授权修改（Executor minProfit 调低） |

> **退化指标核查**：两字段基准值分别为 $3.0$ 与 $0.03$，均远离 $0$（$|B| > 10^{-12}$），计算分母有效，**无退化指标（DEGENERATE Count = 0）**。

### 4.2 未变更字段安全基线隔离（Exact Unchanged Assertion）

以下 13 项全部安全基线、模式与白名单配置保持 **100% 精确未改动**：

1. `executor_version`: `"v2"`（执行器架构版本）
2. `v2_guard_band`: `"profit_band"`（保护带算法）
3. `v2_guard_residual_cap`: `"on"`（残差上限门禁）
4. `v2_guard_residual_gas`: `"once"`（残差 Gas 扣减策略）
5. `gas_limit_est`: `700000`（基准预估 Gas 上限）
6. `gas_buffer`: `1.5`（Gas 预留安全乘数）
7. `slack_blocks`: `25`（区块宽限期）
8. `slack_seconds`: `3`（时间宽限秒数）
9. `allow_hooked_v4`: `false`（严格禁止带 Hook 的 Uniswap V4 池）
10. `allow_algebra`: `false`（严格禁止 Algebra 变体池）
11. `require_base_tax_clear`: `true`（强制代币无转账税白名单）
12. `quote_tokens`: 精确锁定 3 个核心代币（WETH: 18, USDC: 6, USDT: 6）
13. `max_amount_in_by_asset`: 精确锁定各资产最大进场额度，防止超额敞口

### 4.3 统一差异对比（Unified Diff）

```diff
--- /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled/plan_config.json
+++ /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007e_diagnosticplan/plan_config.diagnostic_bps1_net001.json
@@ -6,4 +6,4 @@
-  "min_effective_excess_bps": 3.0,
+  "min_effective_excess_bps": 1.0,
@@ -9,4 +9,4 @@
-  "target_net_usd": 0.03,
+  "target_net_usd": 0.01,
```

- **修改行数统计**：整份文件 25 行中仅修改 2 行，新增 2 行，删除 2 行，净增删行数为 0。
- **文件尾换行一致性**：原文件无文件尾换行符，生成文件严格对齐无换行符，字节数精确为 797 字节。

---

## 5. 科学假设预注册 (Preregistered Hypotheses)

依据第一性原理与统计检验纪律，在任何后续影子实验运行前，明确预注册以下假设：

1. **放宽阈值并不等同于成交量或期望收益的增加**：
   - 放宽阈值属于敏感性诊断探针（Diagnostic Probe），旨在观测更密集候选信号下的管道漏斗行为。
   - **预注册否定假设**：绝不预设或宣称放宽阈值一定会显著提高成交数量（Executed Count）或正向净期望收益（Net EV）。
2. **观测毛利为正绝非净期望收益为正（Observed Positive Gross $\neq$ Net EV）**：
   - 阈值下调后，微利订单（毛利在 $\$0.01 \sim \$0.03$ 区间）得以被构建为计划。
   - 这类订单由于安全垫变薄，对 Gas 价格波动、链上状态争抢和滑点极为敏感。
   - 在未扣除实际 L1 数据可用性费（L1 DA fee）与真实链上收据 GasPrice 的情况下，**微薄的正毛利极易在链上执行后沦为净亏损（Negative EV）**。
3. **链后费用模拟为不可豁免之必要环节 (Fee Simulation Strictly Required)**：
   - 任何由更宽松阈值准入并模拟成功的候选，**必须严格接受完整的链后费用模拟（simulate fee after looser threshold）**。
   - 若未通过完整链后费用与滑点模拟，任何“策略获利提升”的论断均被判定为无效假象。

---

## 6. 测试套件与回归验证

测试套件 `test_t007_diagnostic_plan.py` 覆盖 9 大核心安全与边界场景，运行结果如下：

```
test_01_strict_typing_rejects_injected_bool ... ok
test_02_strict_typing_rejects_nonfinite_and_negative ... ok
test_03_reject_unauthorized_field_modification ... ok
test_04_baseline_integrity_rejects_wrong_sha ... ok
test_05_diagnostic_plan_builder_exact_two_fields ... ok
test_06_degenerate_metric_detection_and_exclusion ... ok
test_07_deterministic_serialization_and_exact_sha ... ok
test_08_manifest_preregistered_hypothesis_and_verdicts ... ok
test_09_full_export_pipeline_on_retained_tmpdir ... ok

----------------------------------------------------------------------
Ran 9 tests in 0.010s

OK
```

- **布尔注入阻断验证**：验证了 `True`/`False` 无法冒充浮点数 `1.0`/`0.0` 或整数，类型验证严格阻断。
- **非有限与负数阻断验证**：验证了 `NaN`、`+Inf`、`-Inf` 及负数被严格拦截。
- **未授权字段变更阻断验证**：验证了篡改 `gas_limit_est`、`allow_hooked_v4`、代币映射或注入外部键时均被立即拒绝。
- **原件 SHA 校验验证**：验证了当基准配置哈希与 `bde4fd80...` 不符时立即抛出 `BaselineIntegrityError`。
- **测试夹具保留验证**：测试创建的所有夹具目录均完整保留于外部 TMPDIR，未执行任何文件删除操作。

---

## 7. 产物交付与哈希清单

产物输出目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007e_diagnosticplan/`

1. **诊断配置文件**：`plan_config.diagnostic_bps1_net001.json`
   - SHA-256: `6a1f241c5fb5ef1dd3353d9de0e869d0e8cfd5d0d7db4636001debdb42b2bba1`
   - 大小: `797 字节`
2. **完整清单文件**：`diagnostic_plan_manifest.json`
   - SHA-256: 动态由生成内容确定，包含全量证据链与源码锚点映射。

本交付物仅包含经过离线验证的计划配置原件，完全隔离于生产执行器与资金通道。
