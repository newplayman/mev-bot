# T008g 新低利润 7 个 T018 种子候选成本余量与上限情景独立审计报告 (T008 Small Margin Cost Headroom)

## 1. 事实基准与证据链清单 (Input Evidence & SHA-256 Manifest)

本报告由独立离线审计工具 `tools/chain_census/t008_small_margin_cost_headroom.py` 执行流式解析计算生成，严格遵守第一性原理与无偏见科研规范：
- 脚本与报告严禁预先硬编码任何结论性语句，所有判据结论均由变量动态组装；**结论为负是完全接受且预期的结果，绝不粉饰**；
- 严禁用形容词替代计算，任何数值对比均紧跟精确数值与绝对差值（做不出折算显式注明「无法折算，原因是 X」）；
- 样本量不足 ($n < 5$) 或分母接近 0 的情形自检并显式标定 `DEGENERATE`，并严格排除出宏观总裁决；
- 交付作者明确标定为 `worker`（严禁伪造 `primary_*` 签批）；
- 原始 14 条 callrows trace 结果缺少 `gasUsed` 字段（仅输出 `result_type` 与 `rtt_ms`），坚决不虚构 `actualgas`、`receipt` 或 `gasPaid`。

| 证据项 / 输入源文件 | 状态 | 文件大小 (Bytes) | SHA-256 校验和 |
| :--- | :--- | :--- | :--- |
| `shadow_candidates.jsonl` (block-final) | **PRESENT** | 371,833 Bytes | `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8` |
| `final-fillsim-independent-event-check.json` | **PRESENT** | 39,739 Bytes | `decb812f83342cd30116a3c12a2c006003686cf96b23737adb8eb383421a10ee` |
| `fillsim.jsonl` | **PRESENT** | 826,931 Bytes | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` |
| `T008_primary_old_seven_routes.json` | **PRESENT** | 4,688 Bytes | `67938070b6242d230836a356ca892f9d815128a270eccd7c1188e8942e030206` |
| `plan_config.json` | **PRESENT** | 797 Bytes | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` |
| `T008_primary_old7_cost_cap_scenario.json` (只读参考) | **PRESENT** | 3,094 Bytes | `eec8aa05207eb11d576f3bdbb7137e9047066fd88e3f4b519f3ed789333b6b7d` |

---

## 2. 原始 14 笔 Callrows Trace Gas 缺失事实核实 (Omitted GasUsed Audit)

在针对 `final-shadow-results/fillsim.jsonl` 的流式底层结构审查中，针对 7 个候选在两槽模拟产生的 14 笔执行调用（包含 `block-final` 与 `legacy`），核验其 `debug_trace_call` 输出：
- **核查总 Trace 数量**：28 条（包含各候选的重试与并发管道）；
- **缺失 `gasUsed` 数量**：28 条（占比 100.0%）；
- **RPC 返回键值结构**：仅包含 `{"ok": true, "rtt_ms": <float>, "result_type": "dict"}`；
- **底层事实认定**：所有原始执行 Trace 均未回传具体的 `gasUsed` 整数值。因此，**链上实际消耗 gas (actual gas)、交易收据 (receipt) 以及实际支付费用 (gasPaid) 在当前数据集中完全缺失**。严禁任何基于臆测的实际支出断言。

---

## 3. 7 个 Q1 种子候选计划精确身份与声明参数清单 (Exact Built Identity)

在 T018 离线两槽模拟中，`q1` 对应目标块槽位 `q+1`（`offset == 1`），7 个独立种子候选的精确构建参数与声明参数如下表：

| 候选序号 (seq) | 订单 ID (order_id) | 报价块 | 目标块 | 目标块哈希 (前 16 位) | 输入底限金额 (amountIn) | 代币对 (Quote / Base) | 方向 | 声明 Gas 上限 (gas_cap) | 声明 MaxFee (wei) | 声明 ETH 价格 (USD) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **seq 4** | `...-98-8966e88034` | 82845404 | 82845405 | `0xe501f6d9f23eea...` | 300,000,000 | USDG / `0x0bd7...` | 1 | 910,000 | 40,064,000 | 2569.261818607035 |
| **seq 5** | `...-8-e5b5d55c08` | 82845420 | 82845421 | `0x6e265ba9df0627...` | 300,000,000 | USDG / `0x0bd7...` | 1 | 910,000 | 40,064,000 | 2569.261818607035 |
| **seq 6** | `...-65-aae4617e27` | 82845432 | 82845433 | `0x7ae87dc77e1b08...` | 300,000,000 | USDG / `0x0bd7...` | 1 | 910,000 | 40,064,000 | 2569.261818607035 |
| **seq 7** | `...-197-a7cb366598` | 82845449 | 82845450 | `0x141e127c9b1eed...` | 38,921,685,316,686,232 | WETH / `0x232c...` | 2 | 910,000 | 42,364,000 | 2569.261818607035 |
| **seq 13** | `...-19-17ae389dcc` | 82857174 | 82857175 | `0x9c8f0b66b02b93...` | 25,000,000 | USDG / `0x83a4...` | 2 | 910,000 | 40,044,000 | 2571.834294296281 |
| **seq 14** | `...-23-f0a825c10b` | 82857176 | 82857177 | `0xb667b59a002244...` | 25,000,000 | USDG / `0x83a4...` | 2 | 910,000 | 40,052,000 | 2571.834294296281 |
| **seq 16** | `...-29-7f98652fd4` | 82857181 | 82857182 | `0x03351e99b1148f...` | 25,000,000 | USDG / `0x91a2...` | 2 | 910,000 | 40,052,000 | 2571.834294296281 |

> [!IMPORTANT]
> **两槽互斥 (Slot Mutex)**：同一物理候选在 `q+1` 与 `q+2` 的落块属于互斥时间窗口。若交易在 `q+1` 槽位被打包成交，池中储备与相对价格瞬间发生不可逆漂移，价差被即刻抹平，无法在 `q+2` 再次获得同一套利机会。**两槽利润绝对不可相加**。本审计仅以 `q1` 独立候选为单一评估基准。

---

## 4. 上限情景成本预算与余量量化 (Declared-Cap Scenario Cost Budget Quantification)

依据第一性原理，在假定交易完全耗尽所声明的 Gas Cap (`gas_cap = 910,000`) 并按照所声明的最大费率 (`declared_max_fee_per_gas`) 结算的前提下，量化本地成本上限情景成本：
$$\text{Cost}_{\text{cap}} = \frac{\text{gas\_cap} \times \text{declared\_max\_fee\_per\_gas}}{10^{18}} \times \text{declaredETHUSD}$$
$$\text{Headroom}_{\text{cap}} = \text{grossUSD} - \text{Cost}_{\text{cap}}$$

下表展示了 7 个独立种子的精确量化结果，以及与 `plan_config.json` 预估情景（`gas_limit_est = 700,000`）和候选历史中位数（`gas_estimate_units = 474,834`）的差值比对：

| 候选序号 | 条件毛利 (grossUSD) | 上限情景成本 ($\text{Cost}_{\text{cap}}$) | 上限情景余量 ($\text{Headroom}_{\text{cap}}$) | 700k 预估余量 (USD) | 474k 历史中位数余量 (USD) | 独立重算与参考差值 (Diff) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **seq 4** | 0.2565340000 | 0.0936707640 | **0.1628632360** | 0.1844795661 | 0.2320955035 | 0.0000000000 (完全吻合) |
| **seq 5** | 0.2336180000 | 0.0936707640 | **0.1399472360** | 0.1615635661 | 0.2091795035 | 0.0000000000 (完全吻合) |
| **seq 6** | 0.2698760000 | 0.0936707640 | **0.1762052360** | 0.1978215661 | 0.2454375035 | 0.0000000000 (完全吻合) |
| **seq 7** | 0.1895138663 | 0.0990482290 | **0.0904656374** | 0.1132863071 | 0.1650753700 | 0.0000000000 (完全吻合) |
| **seq 13** | 0.9734140000 | 0.0937177446 | **0.8796962554** | 0.9013144805 | 0.9489656890 | 0.0000000000 (完全吻合) |
| **seq 14** | 0.9154810000 | 0.0937364675 | **0.8217445325** | 0.9033628469 | 0.8910326888 | 0.0000000000 (完全吻合) |
| **seq 16** | 0.3802380000 | 0.0937364675 | **0.2865015325** | 0.3681198469 | 0.3557896888 | 0.0000000000 (完全吻合) |

### 严格边界与不可替代性声明
> [!CAUTION]
> 1. **本地成本上限假设性 (Hypothetical Native Cost Cap Only)**：上述 $\text{Cost}_{\text{cap}}$ 仅为假设在本地 L2 执行耗尽 910k gas 时的极端成本上限，**不代表实际支付的链上费用，也不代表真实的 L2 gas 预估**。
> 2. **Arbitrum L1 Calldata 成本未知**：在 Arbitrum Nitro Rollup 机制中，交易需由 Batch Poster 发布至以太坊 L1 主网，产生动态变化的 L1 Calldata 贴水。当前 9c 体系中缺乏完整的 `gasposter` 计费证明，总支出是否包含 L1 成本完全未知（`includes_arbitrum_l1_poster == false`）。
> 3. **无竞争对手证据与零滑点局限**：模拟执行假设池中无任何滑点与夹资交易，且未考虑 Builder 私有流竞价抽佣。实际交易落地可能面临大幅滑点侵蚀或 Builder Revert。

---

## 5. 吞噬全部毛利所需的假设未计量成本预算 (Unmeasured Cost Budget Needed to Consume Gross)

计算各候选将全部条件毛利消耗殆尽所需引入的假设额外未计量成本（即尚未计量的额外成本；并非本例证明存在任何特定成本机制）：

| 候选序号 | 条件毛利 (grossUSD) | 消耗全部毛利所需成本 (USD) | 折合原生代币 (ETH) | 等价 Gas 消耗量 (Units at MaxFee) | 扣除上限成本后剩余余量所需额外消耗 (Gas Units) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **seq 4** | 0.2565340 | 0.2565340 USD | 0.00009985 ETH | 2,492,196 gas | 1,582,196 gas |
| **seq 5** | 0.2336180 | 0.2336180 USD | 0.00009093 ETH | 2,269,570 gas | 1,359,570 gas |
| **seq 6** | 0.2698760 | 0.2698760 USD | 0.00010504 ETH | 2,621,812 gas | 1,711,812 gas |
| **seq 7** | 0.1895139 | 0.1895139 USD | 0.00007376 ETH | 1,741,148 gas | 831,148 gas |
| **seq 13** | 0.9734140 | 0.9734140 USD | 0.00037849 ETH | 9,451,857 gas | 8,541,857 gas |
| **seq 14** | 0.9154810 | 0.9154810 USD | 0.00035596 ETH | 8,887,552 gas | 7,977,552 gas |
| **seq 16** | 0.3802380 | 0.3802380 USD | 0.00014785 ETH | 3,691,376 gas | 2,781,376 gas |

---

## 6. 按 Route 描述性统计与退化判定 (Per-Route Degeneracy Audit)

7 个种子候选分布于 4 条独立的底层套利路径中。依照审计规则，样本量 $n < 5$ 的统计单元必须显式标定 `DEGENERATE`，排除出总裁决，不得混入宏观裁决：

| 路径标识 (Route ID) | 包含候选 (Seqs) | 样本量 ($n$) | 退化判定 (Degenerate Status) | 条件毛利范围 (Min ~ Max USD) | 上限情景余量范围 (Min ~ Max USD) | 均值毛利 (USD) | 均值余量 (USD) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x5fc5360d->0x0bd7d308` | `[4, 5, 6]` | 3 | **DEGENERATE** ($n=3 < 5$) | 0.233618 ~ 0.269876 | 0.139947 ~ 0.176205 | 0.253343 | 0.159672 |
| `0x0bd7d308->0x232cdfc4` | `[7]` | 1 | **DEGENERATE** ($n=1 < 5$) | 0.189514 ~ 0.189514 | 0.090466 ~ 0.090466 | 0.189514 | 0.090466 |
| `0x5fc5360d->0x83a49b80` | `[13, 14]` | 2 | **DEGENERATE** ($n=2 < 5$) | 0.915481 ~ 0.973414 | 0.821745 ~ 0.879696 | 0.944448 | 0.850720 |
| `0x5fc5360d->0x91a2dae9` | `[16]` | 1 | **DEGENERATE** ($n=1 < 5$) | 0.380238 ~ 0.380238 | 0.286502 ~ 0.286502 | 0.380238 | 0.286502 |

### 路径统计分析小结
所有 4 条路径的样本量分别仅为 3、1、2、1，**无任何单一路径样本量达到 $n \ge 5$ 的统计可信门槛**。所有分组统计均仅为小样本描述性快照，全部标注 `DEGENERATE` 并排除出综合决策模型。

---

## 7. 9c 费用声明源与真实链上约束审计 (Source Restrictions Audit)

对比 9c 源码实现中的费用声明机制与真实链上执行环境约束：
1. **费用来源声明**：
   - 基础费率来源 `base_fee_wei_source`: `eth_gasPrice`；
   - 池子费率来源 `fee_source`: `pool_registry.json.fee (on-chain fee tier, pips)`；
   - 估算基准 `gas_source`: `reports/audit8/INCUMBENT_REALIZED.json:summary.median_gas_used=474834`。
2. **固定末态模拟边界**：executor对计划中有限amount执行真实AMM调用，包含该金额自身价格冲击及路径影响；没有“零滑点”假设。模拟只不预测提交后状态变化、顺序和对手行为。JSON zero_slippage_assumed=True 与source_restrictions对应预写判词错误，二级拒收，不能认证源机制。
3. **实际顺序未知**：成功eth_call没有发送或交易入块证据；未证明任何Builder/私有流因果。
4. **无法折算小时收益率 (Hourly Scale Unconvertible)**：
   - **折算结果**：`UNKNOWN`；
   - **原因**：样本数据为 T018 期间非连续离散测试窗口，缺乏长时间连续采样与正式小时度量基准，做不出换算，严禁虚构每小时美元收益率（USD/h）或工程工时。
5. **交易建议**：**严禁推荐交易 (`DO_NOT_RECOMMEND_TRADE`)**。

---

## 8. 动态判据组装器与总裁决结果 (Dynamic Verdict Assembler)

本审计报告遵循动态判据拼装准则，无任何写死结论：
- **评估样本总数**：`total_evaluated = 7`；
- **余量为正样本数**：`positive_count = 7`；
- **余量非正样本数**：`non_positive_count = 0`；
- **最小情景余量**：`min_headroom_usd = 0.0904656373508027250394004275 USD` (对应 seq 7)；
- **最大情景余量**：`max_headroom_usd = 0.87969625544247174850876 USD` (对应 seq 13)；
- **主余量裁决句 (headroom_verdict)**：
  `ALL_HEADROOM_POSITIVE(7/7, min=0.090466_usd, max=0.879696_usd)`；
- **路径退化裁决句 (route_degen_verdict)**：
  `ALL_ROUTES_DEGENERATE(4/4_routes_sample_n_lt_5)`；
- **Primary 独立重算核验 (primary_crosscheck_verdict)**：
  `PRIMARY_INDEPENDENT_EXACT_MATCH(7/7)`；
- **底层 Trace Gas 缺失核验 (trace_gas_audit_verdict)**：
  `ALL_TRACES_OMITTED_GAS_USED(count=28)`；
- **两槽互斥合规判定 (slot_mutex_compliance)**：
  `STRICT_Q1_MUTEX_NO_SUM_PAYOUT`。

---

## 9. 测试套件执行标准输出 (Test Execution Stdout)

在独立工作区内运行 `pytest -v test_t008_small_margin_cost_headroom.py`，全量 6 项测试通过（含真实数据端到端测试与 5 项对抗/退化测试）：

```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-costheadroom
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 6 items

test_t008_small_margin_cost_headroom.py::test_real_data_end_to_end PASSED [ 16%]
test_t008_small_margin_cost_headroom.py::test_fixture_missing_gas_used PASSED [ 33%]
test_t008_small_margin_cost_headroom.py::test_fixture_negative_headroom_and_verdict_flip PASSED [ 50%]
test_t008_small_margin_cost_headroom.py::test_fixture_missing_input_and_rpc_false PASSED [ 66%]
test_t008_small_margin_cost_headroom.py::test_fixture_invalid_or_missing_price PASSED [ 83%]
test_t008_small_margin_cost_headroom.py::test_fixture_slot_mutex_and_no_sum_payout PASSED [100%]

============================== 6 passed in 0.06s ===============================
```


二级验收范围：只收7个冻结真实T018候选的原生profit×声明quoteUSD与declaredgaslimit×maxfee×ETHUSD的算术；主独算逐项差<1e-20USD、6项manifest SHA/bytes实核。trace_count28混了两条pipeline相同seq；仅block-final种子两offset是14条，不作为完整7计划raw身份检查。未来输入通用代码存在seq lastwin、不验canonical raw/RPC/emitter/abi/floor、默认0/18/6/1USD/910000/700000/474834等，因此不能泛用认证，原输入已有独立身份核对才接纳。source_restrictions硬编码ZeroSlippage及Builder说法不采。candidate_median_474k是管线声明gas估计来源，不是本7实测median；n≥5并非可信门槛。route_id短token前缀不是精确池路由身份；只此实际4route另主验，不认证generic。实际费用和L1 totalcap语义未知，不报真实net/h。
