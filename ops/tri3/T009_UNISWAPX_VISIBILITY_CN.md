# T009 UniswapX API 可见性时机与链上成交核算报告 (Primary Retry 审计强化版)

## 1. 任务背景与核心审计准则

本普查任务面向 **Robinhood Chain (chainId 4663, 0x1237)** 上部署的 UniswapX 协议，基于实际公开 API 轮询监测数据流 (`orders_poll.jsonl`)、10 笔链上真实成交收据 (`T009_uniswapx_receipt_inputs.json`) 以及同步发起的实时状态捕获流 (`T009_uniswapx_v3_forward`)，进行严格的第一性原理可见性时机核算（Opportunity Timing Accounting），并与成交账本及收据进行离线对账。

### 1.1 核心审计与对账准则
1. **事实为本，结论随判据翻转**：禁止预先写死结论性语句，所有结论必须由判据变量数值动态拼装。结论为负（如链上已被抢占使用、缺少报价必要构件、套利空间退化）是客观真实且符合预期的反映，绝不粉饰。
2. **禁止形容词替代计算**：所有比较严格列出实测值、基准值与数值差值（`value`, `base`, `diff = value - base`）。无法换算之处明确标注「无法折算，原因是 X」。
3. **判据退化自检与显式排除**：对分母接近 0、样本数不足等退化场景显式标注 `DEGENERATE`，并排除于总裁决之外。
4. **公开 API 轮询完整换行截断与哈希冻结**：
   - 严格在完整换行符 (`\n`) 前缀边界截断冻结实际轮询字节流，计算精确 SHA256 哈希值；
   - 逐笔订单跟踪：`firstseen`、`lastseen`、`pollcount`、可见周期、HTTP `Date`/`Age`/`Cache-Control` 标头、`createdAt` 与 `deadline`；
   - 识别已知左截断（Left Censoring）：首帧已存在或前序已存在的订单，真实创建时机早于观测开始，无法作为全网创建时延分母；未观测到的订单无法构成全网分母（No full network denominator）；
   - 严格检测同一 `orderHash` 下的载荷变异投毒（Mutation Poison），变异订单立即排除并归入投毒清单。
5. **成交收据关联与时钟对齐**：
   - 链上区块时间戳为秒级整数整型量化（Second-Quantized），本地观测机与 API 为浮点毫秒/微秒墙上时钟，两者非绝对完美同步；
   - 引入显式算术不确定度区间（`[-1.0s, +1.0s]`），分别归入领先（Before Fill）、落后（After Fill）与秒级量化重叠模棱两可（Exact Second Ambiguous）；
   - 严禁假定「API 消失即成交」（API Disappearance != Filled），消失可能是订单超时、取消或缓存驱逐；
   - 未匹配订单的未来区块头（Future Heads）不构成实时合格。
6. **捕获时序研判与要素完整性**：
   - 严格隔离历史 14 笔反事实静态捕获（`historical_14_freshstate_counterfactual`）与新 V3 实时前瞻捕获（`T009_uniswapx_v3_forward`）；
   - 在新捕获中，若在 `[head - 64, head]` 范围内检测到已知 Fill 且 `fill_block <= head`，确证链上已被抢占使用（`ALREADY_USED_ONCHAIN`）；
   - 64 区块范围内无 Fill 绝非未被使用之证明（Absence in 64 range is NOT proof of unused）；
   - 报告缺失构件（缺少转账税费模型、缺少原生代币封装路由、缺少几何均值报价引擎），严禁基于微小样本量虚构计算 `EV/h`（标记为 `DEGENERATE`）。

---

## 2. 公开 API 轮询字节冻结与订单时序可见性 (API Poll Freeze & Visibility)

### 2.1 轮询字节流冻结元数据
基于当前观测机实际轮询记录文件进行严格换行前缀截断冻结：
- **截断冻结源文件**: `T009_uniswapx_observer/orders_poll.jsonl`
- **冻结字节大小**: `4,933,900` bytes
- **冻结完整换行前缀 SHA256**: `167cb60c0820780ec375b357b2338ac9e5b9a7bcc9f9e7a8844e6e00410a7b66`
- **尾部截断不完整字节数**: `0` bytes (严格完整行对齐)
- **有效解析轮询轮数**: `4,172` 轮
- **HTTP 非 200 异常轮数**: `0` 轮 (错误率: `0.00%`, 差值: `0`)
- **平均轮询间隔**: `0.972` s
- **最大轮询间隔**: `1.463` s (未发生断流跳变)

### 2.2 订单可见性与变异投毒核验
- **独立订单哈希观测总数**: `40` 笔
- **变异编码投毒订单数**: `0` 笔 (差值: `0`，无同 orderHash 突变载荷)
- **已知左截断订单数**: `1` 笔 (`0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65`，源自观测前 `initial_orders_response.json`，占总订单比例: `2.50%`)
- **有效创建至首见 (Created-to-Firstseen) 样本数**: `39` 笔
- **有效创建至首见时延均值**: `0.350` s
- **有效创建至首见时延极值**: 最小值 `0.000` s，最大值 `1.589` s
- **单次轮询返回最大订单数**: `2` 笔
- **50 Cap 截断审计**: 触发 50 上限次数为 `0` 轮 (距离上限差值: `48` 笔，未触发 API 截断，但因公开 API 架构限制仍不可认定为全网全集分母)

---

## 3. 关联 10 笔链上成交收据与时钟对齐 (Receipt Matching & Fill Timing)

### 3.1 样本关联与匹配覆盖度
在主捕获输入 `T009_uniswapx_receipt_inputs.json` 中，共提取出 10 笔真实链上收据及其所属 `Fill` 事件（Topic0: `0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`）：
- **链上 Fill 成交总数**: `10` 笔
- **API 观测成功匹配数**: `10` 笔 (匹配率: `100.0%`, 差值: `0`)
- **未见订单数**: `0` 笔

### 3.2 显式不确定度区间下的时序对账
链上区块时间戳为整型秒，本地观测机时钟为浮点秒。在 `+/-1.0s` 显式量化不确定度区间下分类如下：
1. **API 首见领先于链上成交 (Before Fill, firstseen < fill_ts - 1.0s)**: `6` 笔 (60.0%)
   - `0x66cc88cf`: fill_ts = 1791449676, firstseen = 1791449674.902 (差值: `-1.098` s)
   - `0xc246ff87`: fill_ts = 1791449704, firstseen = 1791449701.909 (差值: `-2.091` s)
   - `0x3529a824`: fill_ts = 1791449924, firstseen = 1791449911.937 (差值: `-12.063` s)
   - `0x89c099c3`: fill_ts = 1791450086, firstseen = 1791450084.292 (差值: `-1.708` s)
   - `0x837a4622`: fill_ts = 1791450100, firstseen = 1791450098.392 (差值: `-1.608` s)
   - `0xf560c48c`: fill_ts = 1791450196, firstseen = 1791450190.657 (差值: `-5.343` s)
2. **秒级量化重叠模棱两可 (Exact Second Ambiguous, |firstseen - fill_ts| <= 1.0s)**: `4` 笔 (40.0%)
   - `0xf7d8b21d`: fill_ts = 1791449979, firstseen = 1791449979.589 (差值: `+0.589` s)
   - `0x461abfd1`: fill_ts = 1791450015, firstseen = 1791450015.332 (差值: `+0.332` s)
   - `0xb580169a`: fill_ts = 1791450030, firstseen = 1791450029.685 (差值: `-0.315` s)
   - `0x3500f6c3`: fill_ts = 1791450153, firstseen = 1791450152.498 (差值: `-0.502` s)
3. **API 首见落后于链上成交 (After Fill, firstseen > fill_ts + 1.0s)**: `0` 笔 (0.0%, 差值: `0`)

### 3.3 时钟源头差异与链语义边界
- API `createdAt` 属于 Uniswap API 服务端的墙上时钟，而非链上交易或订单创建时序；
- **API 消失并不等价于已在链上成交**：在 40 笔观测订单中，若干订单因到达 `deadline` 超期下架或用户取消而消失，不可作为成交的替代指标；
- **未来区块头排除**：未来区块头未匹配订单不属于实时合格样本。

---

## 4. 捕获时序研判与前瞻状态审计 (Measured Acquisition vs Fill)

### 4.1 历史 14 笔反事实捕获隔离
- 数据集 `T009_uniswapx_v3_state_capture.json` 包含 14 笔针对后置 head 的静态状态探测（`order_population: "14 frozen historical orders against fresh head ONLY_COUNTERFACTUAL until contemporaneous order capture"`）；
- 该数据集属于**事后反事实对照样本**，已在此严格隔离，不得混入实时前瞻捕获统计。

### 4.2 新 V3 实时前瞻捕获研判 (`T009_uniswapx_v3_forward`)
在新捕获的 12 笔记录中：
- **总前瞻捕获记录数**: `12` 笔
- **确证已被抢占使用 (Already Used On-chain, fill_block <= head)**: `8` 笔
  - 示例: `0x94bd7a4c` (head = 83213355, fill_block = 83213326, 早于 head 29 个区块成交)
  - 示例: `0x849b068a` (head = 83214083, fill_block = 83214055, 早于 head 28 个区块成交)
  - 示例: `0x4d2ed222` (head = 83214469, fill_block = 83214439, 早于 head 30 个区块成交)
  - 示例: `0xc1abb6f0` (head = 83215635, fill_block = 83215604, 早于 head 31 个区块成交)
  - 示例: `0x79e8c07a` (head = 83215832, fill_block = 83215798, 早于 head 34 个区块成交)
  - 示例: `0x1ab8745c` (head = 83216303, fill_block = 83216266, 早于 head 37 个区块成交)
  - 示例: `0x9a4ae76c` (head = 83219193, fill_block = 83219183, 早于 head 10 个区块成交)
  - 示例: `0x6465bb71` (head = 83225311, fill_block = 83225291, 早于 head 20 个区块成交)
- **64 区块范围内无 Fill 记录 (Absence in 64 range)**: `1` 笔 (`0x0814b9dd`，head = 83224859)
  - **关键审计声明**: 64 个区块范围内无 Fill **绝不能**作为该订单在链上未被使用的证明（可能在更早区块成交、或在别的路由器成交、或已被取消）；
- **区块头捕获缺失 (Head Capture Missing)**: `3` 笔 (`0x7c9055c3`, `0xb72752c3`, `0x64408951`)
- **缺少必要报价构件 (Missing Metadata / Quote Ingredients)**: `5` 笔
  - 存在 5 笔订单因原生输出代币（`0x0000...`）未转化为封装代币（WETH）或无直接 V3 池，导致候选池数为 0 (`candidate_pool_count = 0`)；
  - 普遍缺失转账税费模型（Missing Tax Ingredients）；
  - 普遍缺失几何均值/精确 V3 报价配方（Missing Geometric Quote Ingredients）。

### 4.3 期望收益率 (EV/h) 判定: 显式标记 DEGENERATE
- **测算结论**: `DEGENERATE`
- **折算说明**: 无法折算，原因是样本量 n 极小（前瞻仅 12 笔，有效可报价且未抢占窗口 n = 0），且缺少真实税费模型、封装路由及完整执行对冲价格，严禁虚构外推 `EV/h`。

---

## 5. 判据退化自检与动态决策声明 (Degeneracy Audit & Assembly)

严格遵循无预先写死结论准则，所有结论由判据变量实时驱动拼装：

### 5.1 动态裁决语句集合
1. **API 可见性裁决**:
   > 公开 API 轮询监测到 40 笔独立订单，无变异投毒 (n = 0，差值: 0)，左截断订单 1 笔 (占总订单比例: 2.50%)，有效创建至首见均值 0.350s (有效样本 n = 39)，API 未触发 50 cap 上限 (单次最大订单数: 2，距离 50 差值: 48)。
2. **收据关联裁决**:
   > 10 笔链上成交收据与 API 轮询关联核验中，成功匹配 10 笔 (匹配率: 100.0%)；在 +/-1.0s 显式不确定度区间下，API 首见领先于成交 (Before Fill) 计 6 笔 (差值: 6)，落后于成交 (After Fill) 计 0 笔 (差值: 0)，秒级量化重叠模棱两可 (Exact Second Ambiguous) 计 4 笔 (差值: 4)。
3. **前瞻捕获裁决**:
   > 在新捕获的 12 笔 V3 前瞻记录中，已知在 [head-64, head] 区块内已成交 (fill_block <= head) 计 8 笔 (确证链上已被抢占使用)；64 块范围内无成交记录计 1 笔 (注意：无记录不构成未使用之证明)；缺少池元数据或原生代币封装路由计 5 笔。
4. **EV 收益率裁决**:
   > 预期收益率 EV/h 标记为 DEGENERATE，无法折算，原因是样本量 n 极小且缺少转账税费/原生代币封装/几何均值报价关键构件，严禁虚构外推。

---

## 6. 交付物清单与哈希确证 (Deliverables & Hashes)

本任务所有产物均已生成并验证无误：

1. **执行与审计工具**:
   - `tools/chain_census/t009_uniswapx_visibility.py`
2. **单元测试套件**:
   - `tests/test_t009_uniswapx_visibility.py` (9 passed in 0.06s)
3. **中文审计报告**:
   - `ops/tri3/T009_UNISWAPX_VISIBILITY_CN.md`
4. **输出目录数据产物 (`OUT_DIR`)**:
   - `api_poll_freeze.json` (SHA256 冻结记录)
   - `order_visibility_timing.json` (全量订单可见性生命周期)
   - `receipt_join_timing.json` (10 笔收据 Fill 与 API 时延对账)
   - `v3_forward_capture_audit.json` (前瞻捕获与抢占确证)
   - `run_verdict.json` (机器可读最终动态裁决)

所有代码与产物均严格遵守离线、零网络、零破坏性操作红线。
