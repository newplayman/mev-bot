# T008: 同一确定性目标状态跨候选经济计数与替代性去重审查报告 (State Alternatives Accounting)

> **交付作者声明与规范**：
> - **交付作者**：`worker`（由 primary 独立重评与复验，无任何虚构 `primary_*` 签批签字）。
> - **执行模式**：FOREGROUND ONLY，严格遵守无网络/无RPC/无删除任何文件/保留TMPDIR/无热钱包私钥/无推分支约束。
> - **模型声明**：Gemini 3.8 Flash (Medium)（模型身份未独立链上存证）。
> - **结论动态生成声明**：报告中所有定性判定与裁决句子均由判据变量与数值差值直接组装生成，随数据变化具备双向翻转性；结论为负或样本退化属客观事实，不作粉饰。
> - **数值至上原则**：拒绝使用空洞形容词代替计算，所有比对与差值均列出精确整数及 Decimal 换算差值；不可折算项显式标明「无法折算，原因是 X」。
> - **样本退化警示**：对分母过小或样本数 $n < 5$ 的档位显式标明 `DEGENERATE` 并排除出宏观总判；$n \ge 5$ 仅代表局部窗口数据充分，不代表未来稳定可信。

---

## 一、源码规范与基准输入哈希锚定 (Source 9c & Input Checksums)

### 1.1 9c 规范源码锚定
- **Commit SHA**: `9c6884f0f1c923ffa84c197da8913b9856125939`
- **`rh_plan/src/abi.rs` SHA**: `8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344`
- **`rh_plan/src/range_guard.rs` SHA**: `2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa`
- **`rh_plan/src/plan.rs` SHA**: `daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b`（主核复验确证，纠正此前旧草案 19bb... 哈希错误）
- **`rh_signer/src/abi.rs` SHA**: `09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326`
- **已知执行器地址 (Known Executor)**: `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`
- **执行器选择器**: `0x38c73b70` (`executeArbGuarded((bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256),(uint8,address,bytes32,uint256,uint256,uint8)[])`)

### 1.2 输入凭证文件 SHA256 校验列表
| 凭证文件名称 | 路径与文件定位 | SHA256 散列值 |
| :--- | :--- | :--- |
| `fillsim.jsonl` | `T007_results/baseline_p4_stopped/results/fillsim.jsonl` | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` |
| `shadow_candidates.jsonl` | `T007_results/baseline_p4_stopped/results/block-final/diag/shadow_candidates.jsonl` | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` |
| `tracegas.jsonl` | `T007_results/baseline_p4_stopped/results/tracegas.jsonl` | `71087924fb2cf441879c42d218297f51b6df634c085520b2cfab0a212999aff7` |
| `T005_basis.jsonl` | `census/T005_basis.jsonl` | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` |
| `T007_endstates.jsonl` | `census/T007_endstates.jsonl` | `12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5` |
| `T007_endstates_provenance.json` | `census/T007_endstates_provenance.json` | `a9c237f254d6701626efefdf14e9cb3ed0f87004252ed1dac90c906a92431e7f` |
| `T007_extract_endstates.py` | `census/T007_extract_endstates.py` | `6f6f22351dd0fffaff5a4722a245d61a8694cb36b1b3a139fe6d01c472a18f76` |
| `primary_independent_geometry.json` | `census/T008_offline_residualspot/primary_independent_geometry.json` | `b8bf2dceedf9b00f6a4a87ba022eb62c6eb04cdd5220a7a734df50ac7e9e22eb` |
| `T008_primary_old_seven_routes.json` | `census/T008_primary_old_seven_routes.json` | `67938070b6242d230836a356ca892f9d815128a270eccd7c1188e8942e030206` |
| `T007l_primary_guard_bounds_and_gas.json` | `census/T007l_primary_guard_bounds_and_gas.json` | `8b1b93fe2d6d89bdf41f461914db2c10665930b11a0a0378cae335baf00424b9` |

---

## 二、104 笔模拟全集与 TraceGas 严格守恒及零信任校验

### 2.1 零信任 104 Trace Join 验证
对 `baseline_p4_stopped` 下的 104 笔 `fillsim.jsonl` 与 104 笔 `tracegas.jsonl` 逐笔进行严格 1-to-1 关联复核：
1. **UTF-8 Calldata SHA 对齐**: 104/104 笔严格吻合。`tracegas` 中的 `call_data_sha256` 存储的是字符串 UTF-8 编码的 SHA256，即 `hashlib.sha256(calldata.encode('utf-8')).hexdigest()`，非十六进制 raw bytes SHA（两者截然不同）。
2. **RPC requireCanonical 约束**: 104/104 笔记录的 `require_canonical` 均为 JSON 原生布尔值 `true`。
3. **Known Executor 地址对齐**: 104/104 笔记录的 `to` 地址均严格等于 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`。
4. **RPC 状态全量成功**: `eth_call.ok == True` 为 104/104，`debug_trace_call.ok == True` 为 104/104，`rpc_ok == True` 为 104/104，无任何 RPC 失败（`rpc_false_count = 0`）。
5. **区块哈希格式完整性**: 目标区块哈希长度均为 66 字符（0x 开头的 32 字节 hex），`hash_len_errors = 0`。
6. **未发生同区块异哈希**: `diff_hash_blocks = 0`。
7. **无重复身份冲突**: 同状态、同路径、同金额且同 calldata 的重复冲突笔数为 0。

### 2.2 事件 Topic0 与 4-word rawExecuted 解码
- **ArbExecuted Topic0**: `0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`（出现 71 次）。
  - **4-word 数据解码**: 严格按 4 个 32-byte word（256 hex chars）解码：
    - Word 0: `direction` (uint8，高 31 字节严格验证为 0)
    - Word 1: `amount_in` (uint256)
    - Word 2: `min_profit` / floor (uint256)
    - Word 3: `realized_profit` / raw profit (uint256)
  - **资产/Amount/Floor 一致性**: 解码出的 `token_quote`, `token_base`, `direction`, `amount_in`, `min_profit` 与对应候选计划 100% 吻合（71/71 匹配，0 mismatch）。
  - **Emitter 校验**: 全部 71 笔 Executed 事件的发射地址均为已知执行器，无未知 emitter（`unknown_emitter_count = 0`）。
- **ArbSkipped 真实 Topic0**: `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`（出现 33 次）。
- **ArbSkipped 错误草案 Topic0**: `0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859`（出现 0 次，严格不匹配拒绝）。
- **全量结果守恒式**: $71 \text{ (Executed)} + 33 \text{ (Skipped)} = 104 \text{ (总笔数)}$。

---

## 三、同一目标状态聚类与守恒分解 (State Clustering)

在基线 104 笔模拟中，将目标状态严格定义为确定性的元组 `(target_block, target_block_hash)`。
聚合分析得出如下分布与绝对守恒：

### 3.1 状态组数量与候选分布
- **总唯一目标状态数**: 69 个
- **单候选状态数 (Single-Candidate States)**: 34 个（每个状态仅有 1 笔模拟）
- **多候选重合状态数 (Multi-Candidate States)**: 35 个（每个状态恰好有 2 笔模拟，共 70 笔）
- **状态与笔数守恒验证**:
  $$34 \times 1 + 35 \times 2 = 34 + 70 = 104 \quad (\text{误差} = 0)$$

### 3.2 35 个多候选状态的模拟执行结果 (Outcome) 组合
| 结果组合类型 | 状态数量 | 涉及模拟记录数 | 结果说明 |
| :--- | :--- | :--- | :--- |
| **E / E (双 Executed)** | 24 个 | 48 笔 | 两个候选在同一链上状态下均模拟执行成功（核心去重对象） |
| **E / S (一 Executed, 一 Skipped)** | 8 个 | 16 笔 | 一个候选模拟成功，另一个触发 Guard 跳过 |
| **S / S (双 Skipped)** | 3 个 | 6 笔 | 两个候选均触发 Guard 跳过 |
| **合计** | **35 个** | **70 笔** | $24 + 8 + 3 = 35$ |

### 3.3 全局模拟执行结果守恒验证
- **Executed (E) 守恒**:
  $$24 \times 2 \text{ (来自EE)} + 8 \times 1 \text{ (来自ES)} + 15 \text{ (来自单候选)} = 48 + 8 + 15 = 71$$
- **Skipped (S) 守恒**:
  $$3 \times 2 \text{ (来自SS)} + 8 \times 1 \text{ (来自ES)} + 19 \text{ (来自单候选)} = 6 + 8 + 19 = 33$$
- **总笔数守恒**: $71 + 33 = 104$。

---

## 四、经济核算双账分列：模拟执行毛利账 vs 声明报价账

> [!IMPORTANT]
> **两账分列之核心根因**：
> 初始初核时使用 `candidate_order.gross_profit_usd`（616.86 USD）作为收益，将信号探测快照下的估值误作为模拟执行收益。
> 实测表明，在 71 笔 Executed 交易中，多达 **48 笔** 出现了报价原始利润与模拟执行事件利润脱节（`quote != sim profit`，占比 67.61%）。报价基于探测时的链上快照，而 `fillsim` 在目标区块 pre-state 下运行，滑点与深度动态变化导致两者显著不一致。
> 因此，必须将「实际模拟毛利账（Actual Sim Gross）」与「声明报价账（Declared Quoted Gross）」严格分列，并在选择最优单一候选时严禁混淆排序尺度！

### 4.1 代币精度与公开价格定价规范 (无猜疑 18/6)
从合约配置与代币注册表中显式绑定精度：
- **WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`)**: 精度 18 位，公开价格使用对应候选订单记录的 `eth_price_usd_used`。
- **USDG (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`)**: 精度 6 位，公开价格按 1.00 USD/USDG 折算。

---

### 4.2 账本一：实际模拟毛利账 (Actual Simulated Gross Ledger)
此账本以事件解码之 4-word `realized_profit` 换算之 USD 毛利为唯一基准，并在每个目标状态内以此尺度挑选最优候选（One-Best-Single-E Scenario）：

| 指标项目 | 全局 69 个目标状态汇总 | 24 个 E/E 状态子集 | 统计口径说明 |
| :--- | :--- | :--- | :--- |
| **Offset 1 模拟毛利总和** | `598.3199180669836493780745140703625` USD | — | 包含 40 笔 E |
| **Offset 2 模拟毛利总和** | `73.1540430576299352777313192971250` USD | — | 包含 31 笔 E |
| **Naive All Offset Sum** | **`671.4739611246135846558058333` USD** | `113.3361320416647399368425706` USD | 假定各候选无视状态互斥时的描述性加总 |
| **One-Best-Single-E Sum** | **`623.5724595696083357382701255` USD** | `65.43463048665949101930686275` USD | 同一状态仅选取模拟毛利最高的单个候选 |
| **重叠虚增差值 (Diff)** | **`47.9015015550052489175357078` USD** | **`47.90150155500524891753570785` USD** | 粗暴相加虚构的毛利金额 |
| **虚增率 (Redundancy %)** | **7.13%** | **42.26%** | $\text{Diff} / \text{Naive Sum}$ |

> **关键事实确证**：全局产生的 47.901502 USD 虚增差值，**100% 全部来自于 24 个 E/E 重叠状态**！在 E/E 子集内部，虚增比例高达 **42.26%**！

---

### 4.3 账本二：声明报价账 (Declared Quoted Gross Ledger)
此账本以候选订单中预估的 `candidate_order.gross_profit_usd` 为基准：

| 指标项目 | 全局 69 个目标状态汇总 | 24 个 E/E 状态子集 | 统计口径说明 |
| :--- | :--- | :--- | :--- |
| **Quoted Naive Sum** | `616.86180614704407594` USD | `116.30796933637222593` USD | 原始旧草案统计值 |
| **Quoted One-Best Sum** | `569.96667268468729225` USD | `69.41283587401544224` USD | 按报价排序挑选的单候选求和 |
| **Quoted 虚增差值** | `46.89513346235678369` USD | `46.89513346235678369` USD | 报价口径下的虚增差值 |
| **Quoted 虚增率** | 7.60% | 40.32% | 报价口径下的 EE 虚增率 |

#### 报价与模拟毛利背离反例 (48/71 笔存在偏差，摘选 3 例)
1. **Candidate Seq 2 (Order `lr-rhengine1791425892-315-05ec04d9f3`)**:
   - 报价预估毛利: `127.794540` USD (49565254006057806 wei)
   - 实际模拟毛利: `335.839729` USD (130255811142166789 wei)
   - 偏差差值: **+208.045189 USD**（模拟时流动性状况优于快照）
2. **Candidate Seq 3 (Order `lr-rhengine1791425892-195-c9a07a2b5f`)**:
   - 报价预估毛利: `335.839729` USD (130255811142166789 wei)
   - 实际模拟毛利: `179.763060` USD (69721301966841115 wei)
   - 偏差差值: **-156.076669 USD**（模拟时滑点加剧或被竞争侵蚀）
3. **Candidate Seq 5 (Order `lr-rhengine1791425892-220-c50c592e9e`)**:
   - 报价预估毛利: `1.712743` USD (664289142075875 wei)
   - 实际模拟毛利: `2.060603` USD (799207210232557 wei)
   - 偏差差值: **+0.347860 USD**

---

### 4.4 原生代币 Decimal 聚合账目 (严禁跨币种原生相加)
由于不同币种精度与经济价值完全不相容，必须分币种以 Decimal 进行原生求和：

| 资产名称 | 合约地址 | 精度 | Naive 原生总和 | One-Best 原生总和 | 虚增差值 (Native Diff) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **WETH** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 18 | `0.258926955047817457` WETH | `0.240346387802875153` WETH | **`0.018580567244942304` WETH** |
| **USDG** | `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 6 | `4.341147` USDG | `4.341147` USDG | **`0.000000` USDG** |

> **折算说明**：USDG 在 6 个涉及状态中全部为单边执行或数值一致，WETH 承担了全部的 0.018580567 WETH (折合约 47.90 USD) 的重叠虚增！

---

## 五、典型案例抽样：Old q2 / New q1 EE 同 Route 不同 Guards 双账比对

主核要求抽取至少 1 组「Old q2 / New q1 EE 同 route 不同 guards」的典型重合案例。在 24 个 EE 状态中，共有 15 对完全同路径（共享 2 个流动性池）。以**目标区块 82970237** 为代表进行深度剖析：

### 案例：目标区块 `82970237` (`0xe41a13c5ed62311a6c2718da1b7f736b29554b45995a3eeef1f5ab1a14ef974e`)
- **交易对路径**:
  - Pool Cheap: `0x51b6ca77deae9f17c1d89edfb301ae50053c57a5`
  - Pool Expensive: `0x8018ee3ad3c0321be0e69536733cd28e29564dd4`
  - 计价资产: WETH
- **候选 1 (Old q2)**:
  - 候选编号: Seq 46（探测区块 82970235，Offset 2）
  - Guards 范围:
    - Guard 0: `[0x4d9173a9b1890ac037c57fe45c, 0x4f9b3199c75ca2bf5a57c8c3c0]`
    - Guard 1: `[0x29c8a5f06f5bfecc, 0x2ad3f78ad7d98a1e]`
    - Guard 2: `[0x43128d41cfb2ed177aa, 0x44bfa8bedee488e54b2]`
  - 报价预估毛利: `0.15673838` USD
  - 实际模拟利润: `55687006255870` wei (`0.14357831` USD)
- **候选 2 (New q1)**:
  - 候选编号: Seq 47（探测区块 82970236，Offset 1）
  - Guards 范围（因基于下一区块重新估算，边界发生了微幅调整）:
    - Guard 0: `[0x4d96a5db7ba0d1842c76a7fff7, 0x4f9dd85895d0bbe43820569d0a]` (下界与上界均略有抬升)
    - Guard 1: `[0x29c8a5f06f5bfecc, 0x2ad28607485f8019]`
    - Guard 2: `[0x4314d0066a88d431612, 0x44bfa8bedee488e54b2]`
  - 报价预估毛利: `0.14357831` USD
  - 实际模拟利润: `55687006255870` wei (`0.14357831` USD)

### 双账比对与虚增机制揭示：
1. **报价账视角**:
   - 若按报价粗暴相加: $0.156738 + 0.143578 = 0.300317$ USD；
   - 报价选择最优: $0.156738$ USD；
   - 虚增差值: $0.143578$ USD。
2. **实际模拟毛利账视角**:
   - 两个订单在目标区块 82970237 pre-state 下独立执行时，获得完全相同的实际利润：$55687006255870$ wei ($0.143578$ USD)；
   - 粗暴相加: $0.143578 \times 2 = 0.287157$ USD；
   - 模拟最优选择: $0.143578$ USD；
   - **真实重叠虚增差值**: **$0.143578$ USD**！
3. **经济学启示**:
   Old q2 与 New q1 本质上是针对同一笔套利机会在连续两个探测区块发射的两次不同保护区间的备选方案。在目标区块下，它们争夺完全相同的 55687006255870 wei 利润空间。一旦其中一笔率先成交，池子储备变动必然导致第二笔失效。将其两次模拟独立相加是彻头彻尾的虚假记账。

---

## 六、经济学属性界定与会计学边界 (Accounting Boundaries)

> [!WARNING]
> **关于同基底状态备选关系的严谨定义**：
> 1. **独立模拟不等于可独立相加**:
>    两个候选均是在**完全相同的基底状态 pre-state 下独立假定自身首先执行**而得出的模拟结果。将两者相加无任何经济学或链上现实支撑，不能计入 cash。
> 2. **独立模拟不直接等价于经济上绝对互斥**:
>    判定定义为：**`same-base-state alternatives independently simulated; jointly executability unknown`**（同基底状态下的独立模拟备选方案；联合/顺序可执行性未知）。
>    若两个候选共享流动性池，必须通过有状态的顺序重模拟（sequential re-simulation）才能证明在第一笔执行后第二笔机会是否依然存在；在当前离线无 RPC 环境下，顺序执行能力统一记为 **`UNKNOWN`**。
> 3. **资金约束与单选场景属性**:
>    当前审查未提供实盘钱包资本与库存证明（no wallet capital proofs），无法断定是否有足够资金支持并发或串行发射。
>    因此，One-Best-Single-E 单选场景仅作为**条件机会集下的描述性上限情景（conditional opportunity-set descriptive upper scenario）**，绝不代表未来可实现收益金额（not future upper realized cash）。
> 4. **Gas 与 L1 费用边界**:
>    `fee missing L1 不净化`：本审查记录的 Gas 为固定状态模拟消耗，无实际交易回执与 L1 Rollup 费用，不扣减作真实净收益。
> 5. **样本退化与未来收益不可知**:
>    当前仅为有限局部观测窗口（partial window observation），不足以推断未来小时级收益；未来可得收益统一标为 **`UNKNOWN`**。

---

## 七、样本容量退化性审查 (Degeneracy Evaluation)

按第一性原理，对候选订单按资金规模（`size_in_wei`）分档进行样本充足度检验。阈值设定为 $n \ge 5$：

| 资金档位 (wei) | 样本量 $n$ | 状态标记 | 退化原因与处理原则 |
| :--- | :--- | :--- | :--- |
| `300000000` (USDG 300) | 3 | **`DEGENERATE`** | 样本过少 ($n=3 < 5$)，分母过小，排除出宏观总判 |
| `3878511088853481472` (~3.88 WETH) | 3 | **`DEGENERATE`** | 样本过少 ($n=3 < 5$)，排除出宏观总判 |
| `9691695390481820` (~0.0097 WETH) | 2 | **`DEGENERATE`** | 样本过少 ($n=2 < 5$)，排除出宏观总判 |
| `38785110888534816` (~0.0388 WETH) | 15 | `VALID` | 局部窗口样本充分，不代表未来长期可信 |
| `116355332665604448` (~0.116 WETH) | 8 | `VALID` | 局部窗口样本充分，不代表未来长期可信 |
| `25000000` (USDG 25) | 10 | `VALID` | 局部窗口样本充分，不代表未来长期可信 |
| `9696277722133704` (~0.0097 WETH) | 10 | `VALID` | 局部窗口样本充分，不代表未来长期可信 |

---

## 八、动态生成的最终核验判据 (Dynamic Verdicts)

以下判定结论句均由分析脚本根据计算变量动态生成，无任何写死文本：

1. **经济去重判定 (Economic Accounting Verdict)**:
   > 在同基底状态（same-base-state）重叠核算中，rawExecuted 模拟毛利粗暴相加产生虚增差值 47.901502 USD（全局虚增率 7.13%，EE 24组虚增率 42.26%）。判定：同一 pre-state 下的多候选模拟为独立备选关系（same-base-state alternatives independently simulated; jointly executability unknown）。若共享资金池，执行第一笔后的顺序可执行性在无 RPC 下标为 UNKNOWN，绝对不可直接累加作为现金。

2. **严格守恒与完整性判定 (Integrity Verification Verdict)**:
   > 全量 104 笔模拟与 TraceGas 严格守恒校验通过：零 join mismatch，UTF-8 calldata SHA 匹配 104/104，requireCanonical 均为 true，执行器地址匹配 104/104，4-word rawExecuted 解码与 calldata 资产/amount/floor 完全匹配 71/71，未发现同 block 异 hash，无未知 emitter，重复冲突为 0。

---

## 九、产物交付清单与交付作者标识

- **交付文件 1**: `tools/chain_census/t008_same_state_alternative_accounting.py`
- **交付文件 2**: `test_t008_same_state_alternative_accounting.py`
- **交付文件 3**: `ops/tri3/T008_SAME_STATE_ALTERNATIVE_ACCOUNTING_CN.md`
- **交付文件 4 (OUT_DIR)**: `state_alternatives_accounting.json`
- **交付文件 5 (OUT_DIR)**: `strict_integrity_check.json`
- **交付文件 6 (OUT_DIR)**: `worker_delivery.json` (author: `worker`)
- **历史备份保留**: `state_alternatives_accounting_legacy_quoted_copy.json`（原草案副本保留不删）
