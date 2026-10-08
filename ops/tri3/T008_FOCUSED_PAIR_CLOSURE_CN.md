# T008r 目标输入闭包与实验归因分析报告 (Target Input Closure & Experimental Attribution)

**执行模式**: 离线前台执行 (Foreground Offline Only)  
**执行模型**: `gemini-3.8-flash-medium`  
**负向结论政策**: 负向结论接受，严禁粉饰 (NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING)  
**退化判据政策**: 小样本 ($n < 5$) 与零分母显式标记 `DEGENERATE` 并排除出有效收益归因 (DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY)  
**执行时间**: 2026-10-08T06:29:19Z (UTC)  

---

## 1. 任务背景与核心公理

本报告针对离线聚焦研究输入集合 (8 个种子盈利池 + 33 条在对手套利后至少 2 个独立区块出现正采样且历史观察发起人不超过 5 位的双池路线候选)，构建引擎级代币对输入闭包 (Input Closure)，并审计底层 Rust 引擎规范化与导出观察列表的分组差异。

### 1.1 核心审计公理
1. **输入闭包守恒与附带膨胀**: 在底层引擎架构 (`rh_replay` 与 `engine9c`) 中，池索引按代币对 `(token0, token1)` 统一管理。将某代币对下的全量池保留到观察列表 (`pair_index` / `pair_to_pools`)，将隐式启用该代币对下所有无序双池组合 $\binom{N}{2}$。若实际启用的组合数超过原先显式声明的路线数，多出的组合属于**附带池对组合 (Incidental Pair Combinations)**，构成候选空间膨胀。
2. **结构候选空间与运行时频次隔离**: 仅记录源条件候选空间 (Source-Conditional Candidate Universe)，不将运行时候选触发频次混淆为结构闭包。
3. **真实地址证明与双重闭包核算**:
   - 原生代币零地址 (`0x0000000000000000000000000000000000000000`) 与 Robinhood 链实际 WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`，见 `rh_core::types::WETH_ADDR`) 在导出 JSON 列表 (`Raw O`) 中按字面值逐字解析，未施加别名规范化。
   - 底层 Rust 引擎源码 (`rh_core/src/types.rs`, `rh_core/src/amm_state.rs`) 存在内部规范化函数 `normalize_token_addr`。本报告分别计算并保留**原始导出空间 (Raw O Universe, 66 组合)** 与**假设规范化研究空间 (Hypothetical Normalized Index, 75 组合)**，严格保留 Raw O 不重写、不部署。
4. **历史凭证扫描与现金核算公理**:
   - `T005_basis.jsonl` 总行数 12,404 行包含第 1 行元数据头 (`type: "metadata"`) 与 12,403 笔真实交易。
   - 全库 149 笔缺失金额 (`net_usd is null`) 的交易作为未知金额笔数单独隔离统计，完全未标明金额路线**严禁记为已知零利润**。
   - 现金累加使用 `Decimal` 精确计算并输出为有限 JSON 浮点数字，杜绝二进制浮点舍入漂移。
   - 多跳投影交易 (`len(pools) > 2`) 仅作结构出现关联统计，**严禁将全路由金额分配给双池子集**，严禁在汇总中重复聚合共享交易。
   - 历史捕获金额 (`known_net_usd`) 仅代表对手历史上在链上捕获的现金关联，**严禁视为我方未来增量预期价值 (Incremental EV 判定为 UNKNOWN)**。
5. **退化防线**: 历史样本数 $n < 5$ 显式标记为 `DEGENERATE`，分母为 0 显式标记为 `DEGENERATE`，必须排除出总裁决。

---

## 2. 只读凭证输入清单与 SHA256 冻结哈希

所有输入均为只读凭证，哈希在执行起点完成物理固化：

| 输入凭证名称 | 存储路径 | SHA256 校验和 | 状态 |
| :--- | :--- | :--- | :--- |
| **残差周期汇总** | `.../T008_offline_residualepisodes/t008_residual_episode_summary.json` | `6c046256d2ce57175277e5f3b2a6fd8bea6679055ee6111d1f6e04939b9c3ab7` | 只读锁定 |
| **种子池静态清单** | `.../T008_primary_seed_static_inventory.json` | `d4403f7ceb32cca044b75723395807deaab56a7083e058e770f7f922346a633c` | 只读锁定 |
| **基线观察列表** | `.../T007b_shadowinputs/baseline_watchlist.json` | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 只读锁定 |
| **扩展观察列表** | `.../T007b_shadowinputs/extended_watchlist.json` | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | 只读锁定 |
| **池白名单** | `.../T007b_shadowinputs/pool_whitelist.json` | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 只读锁定 |
| **历史基准日志** | `.../T005_basis.jsonl` | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 只读锁定 |
| **旧7路计划定义** | `.../T008_primary_old_seven_routes.json` | `67938070b6242d230836a356ca892f9d815128a270eccd7c1188e8942e030206` | 只读锁定 (已修正旧文档误写SHA) |
| **可选新O包列表** | `.../T008_offline_focusedinputs/focused_watchlist.json` | `e1fc8f6819c2c21718956dcd7cc6b7aadfd9559fef75a3a35c2bfa6aa22d0608` | 冻结核对 (未修改) |

---

## 3. 目标池全集元数据解析与冲突审计

### 3.1 目标池全集 (Pool Union)
- 种子池数量: 8 个。
- 候选路线数量: 33 条，涉及唯一池数量: 54 个。
- 种子池与候选路线共有池: 1 个 (`0x08c61bce766fd0d83145a71e14c282c592f3ab4b`，在种子池第 1 行与候选路线第 3 组均出现)。
- **目标池全集唯一池数**: $8 + 54 - 1 = 61$ 个。

### 3.2 元数据来源解析结果
- **成功解析池数**: 57 个 (56 个同时存在于 baseline 与 extended，1 个存在于 extended)。
- **元数据冲突池数**: 0 个 (baseline 与 extended 覆盖的 56 个重叠池其费率、代币、场所、hooks 等核心字段完全字节等价)。
- **缺失元数据池数**: 4 个。
  具体缺失池清单如下 (在 baseline 与 extended 中均无记录):
  1. `0xfb5637e6163279cb22fdf15b0fe5239b79e7e025`
  2. `0xc97894fc00c6eeb060838559d905b4c2253fd429`
  3. `0xeb3ad9bd8ce398eee5cbff417a13e16c3388e750`
  4. `0xd8d4383140295276815125fb1886cc3f5d6fbfe2`
  这些缺失池显式标记为 `UNKNOWN / MISSING`，拒绝发明任何默认费率或工厂配置。

---

## 4. 代币对分组与隐式双池闭包候选空间对比

### 4.1 原始导出分组空间 (Raw O Universe, 66 组合)
57 个成功解析元数据的池，按字面代币对进行分组，共得到 **24 个独立代币对**：

| 代币对组规格 | 组数 | 每组组合数 | 该规格总组合数 | 该规格总池数 | 包含代币对示例 / 详情 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **单池对 ($N=1$)** | 3 组 | $\binom{1}{2} = 0$ | 0 组合 | $3 \times 1 = 3$ 池 | 1. `(0x0000...0000, 0x5fc5...d168)` (种子池 0x2410..., V4 原生代币池)<br>2. `(0x05a3...222b, 0x5fc5...d168)` (候选路线1池)<br>3. `(0x0bd7...ad73, 0x4bee...1e18)` (候选路线21池) |
| **2池对 ($N=2$)** | 15 组 | $\binom{2}{2} = 1$ | 15 组合 | $15 \times 2 = 30$ 池 | 15 组严格各含 2 池，每组精确产生 1 个双池组合 |
| **3池对 ($N=3$)** | 5 组 | $\binom{3}{2} = 3$ | 15 组合 | $5 \times 3 = 15$ 池 | 1. `(0x020b...18b4, 0x0bd7...ad73)`<br>2. `(0x0bd7...ad73, 0x39db...4571)`<br>3. `(0x5fc5...d168, 0x83a4...5ba3)`<br>4. `(0x5fc5...d168, 0xaa07...28a3)`<br>5. `(0x5fc5...d168, 0xd060...9eec)` |
| **9池对 ($N=9$)** | 1 组 | $\binom{9}{2} = 36$ | 36 组合 | $1 \times 9 = 9$ 池 | `(0x0bd7d308f8e1639fab988df18a8011f41eacad73, 0x5fc5360d0400a0fd4f2af552add042d716f1d168)` (含种子池 0x8132... 与 8 个候选池) |
| **合计** | **24 组** | - | **66 组合** | **57 池** | **池数守恒: $3 + 30 + 15 + 9 = 57$ 池；组合数守恒: $0 + 15 + 15 + 36 = 66$ 组合** |

### 4.2 假设规范化研究空间 (Hypothetical Normalized Index, 75 组合)
若在离线分析中施加底层引擎的代币规范化映射 (`0x000...0000` $\to$ `0x0bd7d308...`)：
- 原单池对 `(0x0000...0000, 0x5fc5...d168)` 消除，其唯一池 `0x2410...` 合并并入 `(0x0bd7...ad73, 0x5fc5...d168)` 组。
- 该组池数从 9 池增至 10 池，其组合数从 $\binom{9}{2} = 36$ 增至 $\binom{10}{2} = 45$ (+9 组合)。
- 独立代币对数从 24 组减少至 23 组。
- **假设规范化启用组合总数**: $15 + 15 + 45 = 75$ 组合。

### 4.3 空间对比与守恒审计

| 审计维度 | 原始导出空间 (Raw O, 当前基准) | 假设规范化空间 (Hypothetical Normalized) | 空间差值 / 变化分析 |
| :--- | :--- | :--- | :--- |
| **独立代币对数** | 24 组 | 23 组 | -1 组 (原生零地址组并入 WETH 组) |
| **总启用双池组合** | 66 对 | 75 对 | +9 对 (10池全连接组合膨胀) |
| **预期已知对 (Intended Known)** | 32 对 (48.48%) | 33 对 (44.00%) | +1 对 (种子路线 4 原生/WETH跨代币对成功被纳入) |
| **附带产生组合 (Incidental)** | 34 对 (51.52%) | 42 对 (56.00%) | +8 对 (池 0x2410... 与其余 8 个候选池产生 8 个额外附带对) |
| **未知缺失对 (Missing)** | 4 对 | 4 对 | 0 (池元数据缺失保持不变) |
| **声明跨代币歧义对** | 1 对 (`{0x2410..., 0x8132...}`) | 0 对 | -1 对 (歧义在代币规范化下消除) |
| **附带膨胀差值** | 附带池对(34)相比预期已知对(32)多 **+2 对** | 附带池对(42)相比预期已知对(33)多 **+9 对** | 规范化后附带膨胀进一步加剧 |

---

## 5. 底层 Rust 引擎规范化源码证明与导出数据差异审计

通过直接审查代码库 `mev-bot` 中的 Git 提交历史与 Rust 源码证明：

### 5.1 关键提交与源码证据
- **Git 提交标识**: `fc42f2e52b8ff48c9e239abfed9fa3ff9f2d8125` 与 `9c6884f0f1c923ffa84c197da8913b9856125939`。
- **规范化定义** (`rh_core/src/types.rs` 行 9-23):
  ```rust
  pub const ETH_ZERO_ADDR: [u8; 20] = [0u8; 20];
  pub const WETH_ADDR: [u8; 20] = [
      0x0b, 0xd7, 0xd3, 0x08, 0xf8, 0xe1, 0x63, 0x9f, 0xab, 0x98, 0x8d, 0xf1, 0x8a, 0x80, 0x11,
      0xf4, 0x1e, 0xac, 0xad, 0x73,
  ];

  /// Converts token address to normalized form (ETH_ZERO_ADDR -> WETH_ADDR).
  #[inline]
  pub fn normalize_token_addr(addr: [u8; 20]) -> [u8; 20] {
      if addr == ETH_ZERO_ADDR {
          WETH_ADDR
      } else {
          addr
      }
  }
  ```
  证明 Robinhood 链的真实 WETH 规范地址确为 `0x0bd7d308f8e1639fab988df18a8011f41eacad73`。

- **状态管理规范化** (`rh_core/src/amm_state.rs` 行 208-211):
  ```rust
  let pair = (
      normalize_token_addr(meta.token0),
      normalize_token_addr(meta.token1),
  );
  ```
  在每笔日志更新 AMM 状态时，`state.pair` 显式调用 `normalize_token_addr` 将原生零地址规范化为 WETH 地址。

- **导出列表逐字解析** (`rh_replay/src/types.rs` 行 247-265):
  ```rust
  for item in &exported.pair_index {
      let t0 = parse_address(&item.pair.0)?;
      let t1 = parse_address(&item.pair.1)?;
      let pair_key = (t0, t1);
      ...
      pair_to_pools.insert(pair_key, pools);
  }
  ```
  导出 JSON 列表中如果包含原生零地址，解析器直接以 `(0x0000..., token1)` 作为键存入 `pair_to_pools`，**未在加载时施加代币规范化**。

- **块尾闭包与逐字索引成员资格** (`rh_replay/src/pipeline.rs` 行 2252-2262):
  ```rust
  fn touched_pair_closure(&self, touched: &HashSet<PoolId>) -> Vec<(PoolId, PoolId)> {
      // Follow the exported pair index by membership: metadata token normalization/sorting
      // need not equal the exporter's pair-key convention (notably native ETH aliases).
      let token_pairs: std::collections::BTreeSet<_> = touched.iter()
          .filter_map(|pid| self.pool_to_token_pairs.get(pid))
          .flat_map(|pairs| pairs.iter().copied()).collect();
  ```
  引擎源码注释明确指出：块尾闭包严格依据导出 pair_index 中的池成员资格 (`pool_to_token_pairs`) 进行闭包展开，并不依赖元数据代币排序或原生 ETH 别名合成。

- **旧评估函数的键不匹配隐患** (`rh_replay/src/pipeline.rs` 行 1882-1885):
  ```rust
  let updated_pair = self.store.states.get(&pool).map(|s| s.pair);
  if let Some(pair) = updated_pair {
      if let Some(others) = self.wl.pair_to_pools.get(&pair) {
  ```
  若在导出列表中原生代币未规范化 (以 `0x0` 存入 `pair_to_pools`)，而 `state.pair` 经过了规范化 (转为 `0x0bd7...`)，则 `evaluate_updated_pool` 查找将发生失配。

### 5.2 审计裁决
旧 7 路线中的种子路线 4 `{0x2410..., 0x8132...}` 在当前 `Raw O` 导出列表中被判定为跨代币对，**根本原因是导出列表生成端保留了原生零地址字面值，而非整个引擎缺少别名化机制**。在不改写 O 且不部署的前提下，保留 Raw O (66 组合) 作为物理真实基线。

---

## 6. 实际元数据分类审验 (无发明字段)

对原始导出启用组合 (66 对) 依据实际元数据进行分类统计：

### 6.1 场所分布 (Venue Classification)
- **预期已知对 (32 对)**:
  - 跨场所 (`crossvenue`): 29 对 (90.62%)
  - 同场所 (`samevenue`): 3 对 (9.38%)
- **附带池对 (34 对)**:
  - 跨场所 (`crossvenue`): 32 对 (94.12%)
  - 同场所 (`samevenue`): 2 对 (5.88%)

### 6.2 协议与 Hook 分布 (Protocol Classification)
- **预期已知对 (32 对)**:
  - 纯 V3 对 (`plainV3`): 30 对 (93.75%)
  - V3/V4 混合对 (`mixed`): 2 对 (6.25%)
  - 纯 V4 无 Hook (`V4nohook`): 0 对
  - 纯 V4 含 Hook (`V4hook`): 0 对
- **附带池对 (34 对)**:
  - 纯 V3 对 (`plainV3`): 33 对 (97.06%)
  - V3/V4 混合对 (`mixed`): 1 对 (2.94%)
  - 纯 V4 无 Hook (`V4nohook`): 0 对
  - 纯 V4 含 Hook (`V4hook`): 0 对

---

## 7. 历史基准凭证扫描与现金归因审计

扫描 `T005_basis.jsonl`，审计日志行结构：
- **总扫描行数**: 12,404 行
- **元数据头部行**: 1 行 (`{"type": "metadata", "schema": "t005-basis/v1", ...}`)
- **真实链上交易**: 12,403 笔
- **全库未标明金额 (null net_usd) 交易数**: 149 笔 (均为 `CONFIRMED_SINK`，完全隔离保全)

### 7.1 预期已知对历史表现
- 32 个预期已知对中，**32 个全部具有严格相同的历史双池交易凭证** (覆盖率 = 100.0%)。
- 观测交易笔数: 171 笔，已知金额交易 171 笔，未知金额交易 0 笔。
- 累计历史已知净金额: **14.6477 USD** (精确 Decimal 值为 `14.6476922679119806188`)。
- 小样本退化 ($n < 5$): 13 对；非退化 ($n \ge 5$): 19 对。

### 7.2 附带池对历史表现与退化分布
- **总附带池对数**: 34 对。
- **严格双池历史凭证覆盖**: 16 对 (覆盖率 = 47.06%)。
- **历史未观测 (UNOBSERVED)**: 18 对 (未观测率 = 52.94%)。
  - 公理约束: 18 对未观测并不等于已证明其增量利润为零，仅代表历史观测窗口内未被套利对手触发。
- **多跳投影覆盖**: 6 对 (均为 16 对已覆盖中的子集)。
  - 公理约束: 多跳交易仅记录出现关联，全路由金额严禁分摊给双池子集，在汇总中不重复累加。
- **退化分布审计 (在具有历史凭证的 16 对中)**:
  - 小样本退化 ($n < 5$): **5 对** (31.25%)，其历史样本数分别为 1, 1, 1, 1, 2 笔。依据公理，这些对无法提供具有统计显著性的表现证明，显式标为 `DEGENERATE`。
  - 非退化 ($n \ge 5$): **11 对** (68.75%)，其历史样本数介于 7 笔至 157 笔之间。
- **历史捕获现金关联 (Known Cash Association)**:
  - 16 对已观测附带池对共涉及 460 笔严格双池交易，已知金额交易 460 笔，未知金额交易 0 笔。
  - 累计历史捕获已知净金额为 **35.8113 USD** (精确 Decimal 值为 `35.81129804511950209581`)。
  - 公理约束: 35.8113 USD 仅为历史捕获数据之统计关联，严禁视为保留该池集合时的未来增量 EV (Incremental EV 判定为 `UNKNOWN`)。

---

## 8. 自动化裁决与总结清单

由执行脚本动态拼装出的结构化裁决内容如下：

```
【T008r 目标输入闭包与实验归因分析报告】
生成时间(UTC): 2026-10-08T06:29:19.019250+00:00
数据凭证基础: 种子池数=8, 候选路线数=33, 目标池全集=61。
元数据解析结果: 成功解析=57池, 缺失=4池, 冲突=0池。
基准历史凭证扫描: 总扫描行数=12404, 元数据头部行数=1, 真实交易数=12403, 全库未标明金额(null net_usd)交易数=149。
1. 输入闭包候选空间对比 (Source-Conditional Candidate Universe):
   - 原始导出空间 (Raw O Universe, 严格保留未修改): 独立代币对=24 组, 隐式启用组合总数=66 对, 预期已知对=32 对 (48.48%), 附带产生组合=34 对 (51.52%), 未知缺失对=4 对。
   - 假设规范化研究空间 (Hypothetical Normalized Index): 独立代币对=23 组, 隐式启用组合总数=75 对 (+9 对), 预期已知对=33 对, 附带产生组合=42 对。
   - 结构扩展对比: 附带池对数量(34对)相比预期已知对(32对)差值为+2对。
2. 实际元数据分类审验 (无发明字段):
   - 预期已知对: 场所分布={'crossvenue': 29, 'samevenue': 3}, 协议分布={'mixed': 2, 'plainV3': 30}。
   - 附带池对: 场所分布={'crossvenue': 32, 'samevenue': 2}, 协议分布={'plainV3': 33, 'mixed': 1}。
3. 种子池结构歧义审定与规范化来源证明:
   - 声明种子对数=4, 原始同代币对种子对数=3, 原始跨代币对数=1。
   - 判定状态: 在原始导出分组(Raw O)下发现跨代币对声明歧义，共1对: [['0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e', '0x8132252bd65e7c03f7b57739e1db1c58d6ee792f']]。原生零地址与WETH在导出列表中未规范化合并。在假设引擎规范化下，该歧义消除(规范化跨代币对数=0)，种子对被完整包含，启用组合从66扩增至75对(+9对)。
   - 引擎源码证明: git commit fc42f2e5 / 9c6884f0 (rh_core/src/types.rs:17-23, rh_core/src/amm_state.rs:208-211, rh_replay/src/types.rs:247-265, rh_replay/src/pipeline.rs:2252)。
4. 附带池对历史基准与退化审计:
   - 附带池对共34对中，具有精确历史记录为16对 (覆盖率=47.06%)，历史未观测为18对 (未观测率=52.94%)。在有历史记录的16对中，小样本退化(n<5)为5对，非退化为11对。累计历史捕获金额=35.8113 USD (未知金额交易=0笔；仅为历史关联，严禁外推为增量EV)。
5. 总裁决与归因公理约束:
   - 负向结论接受 (NEGATIVE_FINDINGS_ACCEPTED): 保留全量池时附带启用的组合数(34对)超过声明已知对(32对)，差值为+2对，构成了未在原计划中显式建模的评估膨胀。
   - 附带组合中 18 对无历史记录标注为 UNOBSERVED，不等于已知零利润；有记录中的 5 对显式标记为 DEGENERATE (n<5) 并排除出有效收益归因。
   - 多跳投影仅作为结构出现关联记录，全路由金额严禁分配给子集，增量 EV 判定为 UNKNOWN。
```


## 二级独立验收限定 2026-10-08T06:45:46.348561+00:00

当前O导出的66组合=32声明已知+34附带；4条声明缺元数据，1条旧原生V4/WETHV3声明在rawtoken分组中跨键。57池原始分组尺寸1/2/3/9池对应3/15/5/1组。附带34对中16对有exactbasis记录、18对未观测，已知关联现金35.81129804511950209581USD、unknown0。此现金不是留给我方的残余。源码存在zero→真实WETH规范化，但现O仍raw66；实际源索引过滤和假设规范化75是不同输入选择。全引擎不存在别名之旧说法拒收；source指称与通用parser不是本次认证对象。
