# T007i 模拟执行毛利集中度与利润分布普查报告 (Fill Concentration)

## 1. 任务背景与核心判定原则

- **真实记录生命周期分母**：基于 `shadow_candidates.jsonl` 中的记录生命周期（`candidate_seen` / `plan_built` / `gate_result`）独立核算分母；禁止从 `candidate_seen` 载荷包含 `arb_plan` 推定构建成功；缺失 `plan_built` 必须保留在分母中并标记为 `UNKNOWN`。
- **流水线严格隔离**：`block-final` 与 `legacy` 代表不同架构与候选逻辑，严禁合并为同一个执行策略，严禁合并两流水线收益。
- **跨 Block 时间机会独立性**：跨区块具备相同交易对和规模的候选代表不同时间点的独立机会，严禁盲目压制折叠；跨区块重复结构仅作为诊断分析，不压掉时间机会，更不得宣称真实独立已成交。
- **偏移互斥铁律**：$q+1$ 与 $q+2$ 处于互斥执行状态，严禁将两个偏移档位的利润相加。
- **原始事件与严谨校验**：执行事件必须同时满足已知执行器地址 (`KNOWN_EXECUTOR`)、3个原始 Topics、indexed topics 12字节零填充、data 严格 4 字符字长 (256 hex)、direction 满足 uint8、且 RPC 模拟状态为 `RETURNED` 与 `ok=True`。
- **时长证据分级**：采集全量日志耗时 4301.34 秒仅为日志抓取窗口；监督器最终记录 3899.957 秒仅作为诊断窗口；因缺少引擎端活跃执行时间戳证明，正式小时利润与 EV 一律标记为 `UNKNOWN`。
- **反事实性质声明**：所有数据均来自反事实模拟回放（Simulated Counterfactual），绝非真实链上成交。真实链上成交与净额均标记为 `UNKNOWN`。
- **动态判据与退化自检**：禁止写死静态结论；小样本（$n < 5$）显式标明 `DEGENERATE` 并完全排除出总裁决。

---

## 2. 候选全集分母与流水线机会漏斗 (Candidate Total Denominators)

| 指标项 | 统计数值 | 物理含义说明 |
| :--- | :--- | :--- |
| 原始候选记录总数 | 325 | legacy (267) + block-final (58) 原始记录行 |
| block-final 候选生命周期 | seen=20, built=19, unknown=1 | 真实记录生命周期: 19单成功构建, 1单预构建终止(未知) |
| legacy 候选生命周期 | seen=89, built=89, unknown=0 | 真实记录生命周期: 89单全部成功构建 |
| 独立候选订单总数 (seen) | 109 | 109 单独立订单 (bf 20 + legacy 89) |
| 成功构建计划订单数 (built) | 108 | 108 单具备 plan_built 记录 |
| 未知/无计划订单数 (unknown) | 1 | 1 单 (lr-rhengine1791413557-16-3fdeaa57d1) 缺失 plan_built |
| 独立规范计划身份数 (canonical plans) | 70 | 跨区块按 6 元组去重后的策略形态数 (诊断用) |
| fillsim 模拟评估总结果数 | 218 | 模拟器实际评估行数 (q+1: 109, q+2: 109) |
| 监督器诊断时长窗口 | 1.083322 小时 | 3899.957 秒 (DIAGNOSTIC_ONLY) |
| 采集器墙钟时间跨度 | 1.194816 小时 | 4301.34 秒 (日志采集耗时，非engine有效时长) |
| 正式有效时长证明状态 | UNKNOWN | 正式小时/EV缺证UNKNOWN，无engine端真实有效活跃时长证明，仅有监督器诊断与采集日志 |

---

## 3. 逐流水线、逐 Offset 模拟毛利集中度与分布 (Pipeline & Offset Isolated Concentration)

### 3.block-final_q1 流水线 [block-final] - 偏移档位 $q+1$ 评估分析

- **总评估行数**：20 行
- **ArbExecuted 成功笔数**：7 笔
- **去重后独立时间机会数**：7 个
- **模拟总毛利额**：3.218675 USD
- **原生代币利润分布**：`{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 3029161, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}`
- **退化标记**：`False` (无退化，样本充足)

#### 集中度阶梯 (Top-K Concentration)

| 阶梯档位 | 累计模拟毛利 (USD) | 占比份额 (Share) | 有效可用机会数 | 退化判定 |
| :--- | :--- | :--- | :--- | :--- |
| Top-1 | 0.973414 | 30.2427% | 1 | VALID |
| Top-3 | 2.269133 | 70.4990% | 3 | VALID |
| Top-5 | 2.795543 | 86.8538% | 5 | VALID |

#### 剔除头部计划后的尾部稳健性与条件收益 (Tail Truncation Robustness)

| 剔除策略 | 剩余机会数 | 剩余模拟毛利 (USD) | 诊断条件 USD/h | 正式 USD/h | 原生代币利润汇总 | 退化状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 去除 Top-1 | 6 | 2.245261 | 2.072570 | UNKNOWN | `{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 2055747, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}` | VALID |
| 去除 Top-3 | 4 | 0.949542 | 0.876509 | UNKNOWN | `{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 760028, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}` | DEGENERATE: 剔除Top-3后剩余机会数 4 小于门槛 5 |
| 去除 Top-5 | 2 | 0.423132 | 0.390587 | UNKNOWN | `{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 233618, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}` | DEGENERATE: 剔除Top-5后剩余机会数 2 小于门槛 5 |

#### 跨区块重复策略形态诊断 (Strategy Signatures Diagnostic)

| 策略签名 (6元组) | 触发区块数 | 出现高度列表 | 累计毛利 (USD) |
| :--- | :--- | :--- | :--- |
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168:0x0bd7d...` | 3 | `[82845405, 82845421, 82845433]` | 0.760028 |
| `0x0bd7d308f8e1639fab988df18a8011f41eacad73:0x232cd...` | 1 | `[82845450]` | 0.189514 |
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168:0x83a49...` | 2 | `[82857175, 82857177]` | 1.888895 |
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168:0x91a2d...` | 1 | `[82857182]` | 0.380238 |

#### 多维分组统计 (Multi-Dimensional Groupings)

> [!WARNING]
> **重叠池组不可加警示**：重叠池组不可加：不同路径涉及相同流动性池，池统计数据存在重叠交集，严禁跨池求和。

**1. Hooked 分组**：
- `NON_HOOKED`: 7 个机会, 总毛利 3.218675 USD

**2. 规模分档分组**：
- `SIZE_0_50_TO_1_00_USD`: 2 个机会, 总毛利 1.888895 USD
- `SIZE_0_25_TO_0_50_USD`: 3 个机会, 总毛利 0.906648 USD
- `SIZE_LT_0_25_USD`: 2 个机会, 总毛利 0.423132 USD

**3. 交易对 (Pair) 分组**：
- `0x5fc5360d0400a0fd4f2af552add042d716f1d168/0x83a49b808f8d5e02cb2931cd2352988f498e5ba3`: 2 个机会, 总毛利 1.888895 USD
- `0x5fc5360d0400a0fd4f2af552add042d716f1d168/0x91a2dae9699f0b82540b5886b0d8759c22820ba3`: 1 个机会, 总毛利 0.380238 USD
- `0x0bd7d308f8e1639fab988df18a8011f41eacad73/0x5fc5360d0400a0fd4f2af552add042d716f1d168`: 3 个机会, 总毛利 0.760028 USD
- `0x0bd7d308f8e1639fab988df18a8011f41eacad73/0x232cdfc415d10b673845d83dc02ba2eabe7e30d1`: 1 个机会, 总毛利 0.189514 USD

**4. 涉及单池 (Pool) 分组（重叠池）**：
- 池 `0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d`: 2 个机会, 关联毛利 1.888895 USD
- 池 `0x08c61bce766fd0d83145a71e14c282c592f3ab4b`: 2 个机会, 关联毛利 1.888895 USD
- 池 `0x008d840b94c02cd33de9346fff07e2d810789791`: 1 个机会, 关联毛利 0.380238 USD
- 池 `0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded`: 1 个机会, 关联毛利 0.380238 USD
- 池 `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e`: 3 个机会, 关联毛利 0.760028 USD
- 池 `0x8132252bd65e7c03f7b57739e1db1c58d6ee792f`: 3 个机会, 关联毛利 0.760028 USD
- 池 `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39`: 1 个机会, 关联毛利 0.189514 USD
- 池 `0x39a200271525e9641e799127bdab299daef21953`: 1 个机会, 关联毛利 0.189514 USD

### 3.block-final_q2 流水线 [block-final] - 偏移档位 $q+2$ 评估分析

- **总评估行数**：20 行
- **ArbExecuted 成功笔数**：7 笔
- **去重后独立时间机会数**：7 个
- **模拟总毛利额**：3.160996 USD
- **原生代币利润分布**：`{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 2971482, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}`
- **退化标记**：`False` (无退化，样本充足)

#### 集中度阶梯 (Top-K Concentration)

| 阶梯档位 | 累计模拟毛利 (USD) | 占比份额 (Share) | 有效可用机会数 | 退化判定 |
| :--- | :--- | :--- | :--- | :--- |
| Top-1 | 0.915481 | 28.9618% | 1 | VALID |
| Top-3 | 2.211454 | 69.9607% | 3 | VALID |
| Top-5 | 2.737864 | 86.6140% | 5 | VALID |

#### 剔除头部计划后的尾部稳健性与条件收益 (Tail Truncation Robustness)

| 剔除策略 | 剩余机会数 | 剩余模拟毛利 (USD) | 诊断条件 USD/h | 正式 USD/h | 原生代币利润汇总 | 退化状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 去除 Top-1 | 6 | 2.245515 | 2.072805 | UNKNOWN | `{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 2056001, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}` | VALID |
| 去除 Top-3 | 4 | 0.949542 | 0.876509 | UNKNOWN | `{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 760028, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}` | DEGENERATE: 剔除Top-3后剩余机会数 4 小于门槛 5 |
| 去除 Top-5 | 2 | 0.423132 | 0.390587 | UNKNOWN | `{"0x5fc5360d0400a0fd4f2af552add042d716f1d168": 233618, "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}` | DEGENERATE: 剔除Top-5后剩余机会数 2 小于门槛 5 |

#### 跨区块重复策略形态诊断 (Strategy Signatures Diagnostic)

| 策略签名 (6元组) | 触发区块数 | 出现高度列表 | 累计毛利 (USD) |
| :--- | :--- | :--- | :--- |
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168:0x0bd7d...` | 3 | `[82845406, 82845422, 82845434]` | 0.760028 |
| `0x0bd7d308f8e1639fab988df18a8011f41eacad73:0x232cd...` | 1 | `[82845451]` | 0.189514 |
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168:0x83a49...` | 2 | `[82857176, 82857178]` | 1.830962 |
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168:0x91a2d...` | 1 | `[82857183]` | 0.380492 |

#### 多维分组统计 (Multi-Dimensional Groupings)

> [!WARNING]
> **重叠池组不可加警示**：重叠池组不可加：不同路径涉及相同流动性池，池统计数据存在重叠交集，严禁跨池求和。

**1. Hooked 分组**：
- `NON_HOOKED`: 7 个机会, 总毛利 3.160996 USD

**2. 规模分档分组**：
- `SIZE_0_50_TO_1_00_USD`: 2 个机会, 总毛利 1.830962 USD
- `SIZE_0_25_TO_0_50_USD`: 3 个机会, 总毛利 0.906902 USD
- `SIZE_LT_0_25_USD`: 2 个机会, 总毛利 0.423132 USD

**3. 交易对 (Pair) 分组**：
- `0x5fc5360d0400a0fd4f2af552add042d716f1d168/0x83a49b808f8d5e02cb2931cd2352988f498e5ba3`: 2 个机会, 总毛利 1.830962 USD
- `0x5fc5360d0400a0fd4f2af552add042d716f1d168/0x91a2dae9699f0b82540b5886b0d8759c22820ba3`: 1 个机会, 总毛利 0.380492 USD
- `0x0bd7d308f8e1639fab988df18a8011f41eacad73/0x5fc5360d0400a0fd4f2af552add042d716f1d168`: 3 个机会, 总毛利 0.760028 USD
- `0x0bd7d308f8e1639fab988df18a8011f41eacad73/0x232cdfc415d10b673845d83dc02ba2eabe7e30d1`: 1 个机会, 总毛利 0.189514 USD

**4. 涉及单池 (Pool) 分组（重叠池）**：
- 池 `0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d`: 2 个机会, 关联毛利 1.830962 USD
- 池 `0x08c61bce766fd0d83145a71e14c282c592f3ab4b`: 2 个机会, 关联毛利 1.830962 USD
- 池 `0x008d840b94c02cd33de9346fff07e2d810789791`: 1 个机会, 关联毛利 0.380492 USD
- 池 `0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded`: 1 个机会, 关联毛利 0.380492 USD
- 池 `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e`: 3 个机会, 关联毛利 0.760028 USD
- 池 `0x8132252bd65e7c03f7b57739e1db1c58d6ee792f`: 3 个机会, 关联毛利 0.760028 USD
- 池 `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39`: 1 个机会, 关联毛利 0.189514 USD
- 池 `0x39a200271525e9641e799127bdab299daef21953`: 1 个机会, 关联毛利 0.189514 USD

### 3.legacy_q1 流水线 [legacy] - 偏移档位 $q+1$ 评估分析

- **总评估行数**：89 行
- **ArbExecuted 成功笔数**：1 笔
- **去重后独立时间机会数**：1 个
- **模拟总毛利额**：0.189514 USD
- **原生代币利润分布**：`{"0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}`
- **退化标记**：`True` (DEGENERATE: 独立机会数 n=1 小于最小非退化样本门槛 5)

#### 集中度阶梯 (Top-K Concentration)

| 阶梯档位 | 累计模拟毛利 (USD) | 占比份额 (Share) | 有效可用机会数 | 退化判定 |
| :--- | :--- | :--- | :--- | :--- |
| Top-1 | 0.189514 | 100.0000% | 1 | DEGENERATE: 独立机会数 n=1 小于最小非退化样本门槛 5 |
| Top-3 | 0.189514 | 100.0000% | 1 | DEGENERATE: 可用样本数 1 小于要求的 top_3 |
| Top-5 | 0.189514 | 100.0000% | 1 | DEGENERATE: 可用样本数 1 小于要求的 top_5 |

#### 剔除头部计划后的尾部稳健性与条件收益 (Tail Truncation Robustness)

| 剔除策略 | 剩余机会数 | 剩余模拟毛利 (USD) | 诊断条件 USD/h | 正式 USD/h | 原生代币利润汇总 | 退化状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 去除 Top-1 | 0 | 0.000000 | 0.000000 | UNKNOWN | `{}` | DEGENERATE: 剔除Top-1后剩余机会数 0 小于门槛 5 |
| 去除 Top-3 | 0 | 0.000000 | 0.000000 | UNKNOWN | `{}` | DEGENERATE: 剔除Top-3后剩余机会数 0 小于门槛 5 |
| 去除 Top-5 | 0 | 0.000000 | 0.000000 | UNKNOWN | `{}` | DEGENERATE: 剔除Top-5后剩余机会数 0 小于门槛 5 |

#### 跨区块重复策略形态诊断 (Strategy Signatures Diagnostic)

| 策略签名 (6元组) | 触发区块数 | 出现高度列表 | 累计毛利 (USD) |
| :--- | :--- | :--- | :--- |
| `0x0bd7d308f8e1639fab988df18a8011f41eacad73:0x232cd...` | 1 | `[82845450]` | 0.189514 |

#### 多维分组统计 (Multi-Dimensional Groupings)

> [!WARNING]
> **重叠池组不可加警示**：重叠池组不可加：不同路径涉及相同流动性池，池统计数据存在重叠交集，严禁跨池求和。

**1. Hooked 分组**：
- `NON_HOOKED`: 1 个机会, 总毛利 0.189514 USD

**2. 规模分档分组**：
- `SIZE_LT_0_25_USD`: 1 个机会, 总毛利 0.189514 USD

**3. 交易对 (Pair) 分组**：
- `0x0bd7d308f8e1639fab988df18a8011f41eacad73/0x232cdfc415d10b673845d83dc02ba2eabe7e30d1`: 1 个机会, 总毛利 0.189514 USD

**4. 涉及单池 (Pool) 分组（重叠池）**：
- 池 `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39`: 1 个机会, 关联毛利 0.189514 USD
- 池 `0x39a200271525e9641e799127bdab299daef21953`: 1 个机会, 关联毛利 0.189514 USD

### 3.legacy_q2 流水线 [legacy] - 偏移档位 $q+2$ 评估分析

- **总评估行数**：89 行
- **ArbExecuted 成功笔数**：1 笔
- **去重后独立时间机会数**：1 个
- **模拟总毛利额**：0.189514 USD
- **原生代币利润分布**：`{"0x0bd7d308f8e1639fab988df18a8011f41eacad73": 73761990689414}`
- **退化标记**：`True` (DEGENERATE: 独立机会数 n=1 小于最小非退化样本门槛 5)

#### 集中度阶梯 (Top-K Concentration)

| 阶梯档位 | 累计模拟毛利 (USD) | 占比份额 (Share) | 有效可用机会数 | 退化判定 |
| :--- | :--- | :--- | :--- | :--- |
| Top-1 | 0.189514 | 100.0000% | 1 | DEGENERATE: 独立机会数 n=1 小于最小非退化样本门槛 5 |
| Top-3 | 0.189514 | 100.0000% | 1 | DEGENERATE: 可用样本数 1 小于要求的 top_3 |
| Top-5 | 0.189514 | 100.0000% | 1 | DEGENERATE: 可用样本数 1 小于要求的 top_5 |

#### 剔除头部计划后的尾部稳健性与条件收益 (Tail Truncation Robustness)

| 剔除策略 | 剩余机会数 | 剩余模拟毛利 (USD) | 诊断条件 USD/h | 正式 USD/h | 原生代币利润汇总 | 退化状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 去除 Top-1 | 0 | 0.000000 | 0.000000 | UNKNOWN | `{}` | DEGENERATE: 剔除Top-1后剩余机会数 0 小于门槛 5 |
| 去除 Top-3 | 0 | 0.000000 | 0.000000 | UNKNOWN | `{}` | DEGENERATE: 剔除Top-3后剩余机会数 0 小于门槛 5 |
| 去除 Top-5 | 0 | 0.000000 | 0.000000 | UNKNOWN | `{}` | DEGENERATE: 剔除Top-5后剩余机会数 0 小于门槛 5 |

#### 跨区块重复策略形态诊断 (Strategy Signatures Diagnostic)

| 策略签名 (6元组) | 触发区块数 | 出现高度列表 | 累计毛利 (USD) |
| :--- | :--- | :--- | :--- |
| `0x0bd7d308f8e1639fab988df18a8011f41eacad73:0x232cd...` | 1 | `[82845451]` | 0.189514 |

#### 多维分组统计 (Multi-Dimensional Groupings)

> [!WARNING]
> **重叠池组不可加警示**：重叠池组不可加：不同路径涉及相同流动性池，池统计数据存在重叠交集，严禁跨池求和。

**1. Hooked 分组**：
- `NON_HOOKED`: 1 个机会, 总毛利 0.189514 USD

**2. 规模分档分组**：
- `SIZE_LT_0_25_USD`: 1 个机会, 总毛利 0.189514 USD

**3. 交易对 (Pair) 分组**：
- `0x0bd7d308f8e1639fab988df18a8011f41eacad73/0x232cdfc415d10b673845d83dc02ba2eabe7e30d1`: 1 个机会, 总毛利 0.189514 USD

**4. 涉及单池 (Pool) 分组（重叠池）**：
- 池 `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39`: 1 个机会, 关联毛利 0.189514 USD
- 池 `0x39a200271525e9641e799127bdab299daef21953`: 1 个机会, 关联毛利 0.189514 USD

---

## 4. 动态综合裁决与第一性原理结论 (Dynamic Census Verdict)

- **总裁决状态**：`PARTIAL_VALID`
- **有效非退化项**：`['block-final_q1', 'block-final_q2']`
- **退化排除项**：`['legacy_q1', 'legacy_q2']`
- **真实链上成交状态**：`UNKNOWN` (无真实交易发笔，无真实收据，仅为模拟反事实)
- **真实链上净额**：`UNKNOWN` (无真实扣税与 L1 Rollup 结算证明)
- **正式小时收益与EV**：`UNKNOWN` (无引擎端真实活跃证明)
- **q1+q2 利润相加禁止执行**：`True`
- **跨流水线利润合并禁止执行**：`True`

### 裁决明细陈述 (Dynamic Narrative)

- 候选总分母=325 原始记录 (独立订单数=109)
- 分流水线分母: block-final=20 seen / 19 built / 1 unknown; legacy=89 seen / 89 built / 0 unknown
- 全集成功构建订单数=108, 未知/无计划订单数=1, 拒绝数=0
- 独立规范计划身份数=70
- 退化流水线与偏移=[legacy_q1, legacy_q2] (样本数 n < 5)
- 有效非退化流水线与偏移=[block-final_q1, block-final_q2] (样本数 n >= 5)
- 综合裁决状态=PARTIAL_VALID
- 说明=有效非退化项=[block-final_q1, block-final_q2]；退化排除项=[legacy_q1, legacy_q2]；流水线收益与偏移档位严格隔离，禁止跨流水线合并与跨偏移累加。
- 正式小时收益与EV=UNKNOWN (原因: 正式小时/EV缺证UNKNOWN，无engine端真实有效活跃时长证明，仅有监督器诊断与采集日志)

---

## 5. 依赖输入与证据校验基线 (Input Evidence Hashes)

- `fillsim.jsonl`: `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6`
- `supervisor.jsonl`: `2aa4184ea5f167ff344212cbdb031c50e9bcde3e129d1562ef6755cdd07a3101`
- `supervisor_final.json`: `6e9fc6a58aa68221458e6cfa766fc79dadffc5402b9a5231c2e199dbfe0b5605`
- `legacy_shadow_candidates.jsonl`: `6209aadfe021ff0805b42f31e2fc58e03e895a473761b368ab8a690e7a70a9a7`
- `block_final_shadow_candidates.jsonl`: `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8`
- `t051_engine_source.tar.gz`: `MISSING_FUTURE_INPUT_NOT_SUPPLIED`
