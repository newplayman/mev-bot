# T010 新同机订单观测窗口实测时延账本技术文档 (NODE WINDOW TIMING LEDGER)

## 一、 背景与第一性原理

在历史观测（旧 T009）中，订单抓取主要由本地 Mac 客户端跨机向远程 API 轮询发起，导致由于 API 网关服务器与 Mac 本地机器之间缺乏纳秒/毫秒级时钟对齐，计算出的订单到达时延出现了非物理因果的负延迟（例如 `created_to_firstseen_s = -0.098446s`）。此外，旧观测无法测得同机内直连节点的底层 RPC 真实交互时延（从 HTTP 响应返回到 Header/Quoter/AMM RPC 调用的全流程物理耗时）。

本任务（T010）基于云端同机运行的镜像原件（`T009_nodepaired_runtime`，执行宿主 Node PID 430703），构建**新同机订单观测窗口实测时延账本**。
全套实现严格恪守以下原则：
1. **纯离线运行**：零网络、零 RPC、零 SSH、零 HTTP、零浏览器交互，严禁删除任何文件。
2. **禁止预先写死结论性语句**：所有裁决与结论句均由判据变量与数值计算动态拼接，能随输入数据完全翻转；明确负向结论为正常、可预期且必须如实记录的结果，严禁粉饰。
3. **禁止用形容词替代计算**：所有对比必须紧跟实测数值与差值（`current vs baseline (delta)`）；无法换算则显式写明原因。
4. **判据退化自动识别与隔离**：分母为零或样本量 $n < 5$ 时显式标记 `DEGENERATE`，自动排除出总裁决，绝不混入主结论。
5. **时钟域隔离与守护**：保留原始字段 `capture.clock_domain = "MAC_CLIENT"` 不伪改，依据 `PRIMARY_PROVENANCE.json` 判定实际时钟域为 `NODE_REMOTE`。跨时钟域相减直接抛出拦截并标记 `REJECTED_CROSS_MACHINE_CLOCK_DOMAIN`。
6. **真实 RPC 计数覆盖**：严禁采信 5000 保留预算，从连续实际请求响应 ID（1 至 165）精确统计。
7. **认证分级严守**：严禁将 worker 端自称的 `quoter_success` 直接作为已验 `Resolved`；仅在 Primary 独立核验文件 SHA256 严格匹配时，才将对应订单标记为权威 `Resolved`。

---

## 二、 来源清点 (Source Inventory)

工具在离线执行前，对输入原件执行完整 SHA256 校验和清点：

| 资产标识 | 相对路径 / 描述 | 文件大小 (Bytes) | SHA256 哈希值 | 校验状态 |
| :--- | :--- | :--- | :--- | :--- |
| `order_captures` | `T009_nodepaired_runtime/order_captures.jsonl` | 556,746 | `d903eafbc3832144fc6a723979c7894dbf3fd457f0e28952af4da4b86b54f8c9` | 存在已核验 |
| `api_polls` | `T009_nodepaired_runtime/api_polls.jsonl` | 1,707,733 | `f2ad480c833eaa7df08ef79b543d635c41ae6847ba444fd2131b1d6b314c187b` | 存在已核验 |
| `state` | `T009_nodepaired_runtime/state.json` | 215 | `c3befa22232c9bf8aeaa835133e5d9ae61f99869978abfb60697e8f9755b691e` | 存在已核验 |
| `progress` | `T009_nodepaired_runtime/progress.json` | 133 | `ce60e27acb2ce1716b72b36de6d8d9423738fb648d059e656a253aed78caa637` | 存在已核验 |
| `provenance` | `T009_nodepaired_runtime/PRIMARY_PROVENANCE.json` | 647 | `2cc9a4d75b0219c575338eb797125ac687c454c2974d18d91f9713f16089c1e3` | 存在已核验 |
| `primary_check` | `T009_primary_nodepaired_prefix_independent_check.json` | 13,133 | `ffb15aa63f0b762f0dbc9a843f59dfb0868a0a362c7c5ecb0a341a0911914fe8` | 存在已核验 |
| `fill_check` | `T009_primary_node_prefix_fill_1353Z_independent_check.json` | 5,221 | `1d8e1f45f287b78f64d8821ae238b0fbe10ec7016cc39be42f50e6590560ccee` | 存在已核验 |
| `old_window_final` | `T009_uniswapxwindowfinal/t009_uniswapx_window_final_report.json` | 101,283 | `4b9cdde4f65dba82a18395c3639fbbde5566bacf11ec484cb4c9ae195889d21c` | 存在（历史对比） |
| `old_visibility` | `T009_uniswapxvisibility/order_visibility_timing.json` | 21,840 | `8642ec328bbdd9ab959a9b1005f843c8cd20e9e335fdb66b90d8d176e701cdb7` | 存在（历史对比） |

---

## 三、 动态轮询与订单累计测定结果

### 1. API 轮询流 (API Pollstream) 审计
- **总轮询次数**: 1,102 次
- **HTTP 状态码**: 100% 成功（HTTP 200: 1,102 次，错误: 0 次）
- **时间跨度**: 1,101.190 秒（约 18.35 分钟）
- **轮询往返网络耗时 (RTT)**:
  - 均值: 0.046183s
  - 中位数: 0.044101s
  - 最短: 0.038162s
  - 最长: 0.203306s
  - P95: 0.052601s
  - P99: 0.076326s
- **轮询调度间隔**:
  - 均值: 0.999264s
  - 中位数: 0.999797s
  - 标准差: 0.007604s
- **订单检出分布**: 1,102 次轮询中，共有 90 次轮询检出订单实例，累计去重捕获新订单 13 笔。

### 2. 真实 RPC 请求响应审计 (排斥保留预算)
- **实际 RPC 请求响应总数**: 165 次。
- **Request ID 连续性**: 1 到 165，严格递增连续，无任何遗漏丢包（`ids_strictly_consecutive: True`）。
- **保留预算 vs 真实消耗**:
  - 设定上限 `max_rpc`: 5,000 次
  - 实际仅消耗 165 次，差值未消耗 4,835 次（利用率 3.30%）。
  - 严禁采信 5,000 的估算值，账本真实落盘精确为 165 次。
- **分类 RPC 响应延迟统计**:
  - `header` (13 次): 均值 0.001716s，中位数 0.001464s
  - `official_quoter` (13 次): 均值 0.002879s，中位数 0.002829s
  - `nonce_bitmap` (13 次): 均值 0.001925s，中位数 0.001725s
  - `swapper_balance` (13 次): 均值 0.001886s，中位数 0.001973s
  - `swapper_allowance` (13 次): 均值 0.001736s，中位数 0.001830s
  - `post_header` (13 次): 均值 0.001402s，中位数 0.001298s
  - `chain` (13 次): 均值 0.001874s，中位数 0.001882s
  - `quoter_code` (13 次): 均值 0.001552s，中位数 0.001458s
  - `amm_*` (61 次): 均值 0.002206s，中位数 0.002047s

---

## 四、 核心时延账本 (On-Node Latency Ledger)

同机环境消除了跨机网络延迟与时钟偏差，测得的真实端到端时延账本如下：

| 阶段 / 观测指标 | 样本量 $n$ | 均值 (s) | 中位数 (s) | P95 (s) | Min (s) | Max (s) | 备注说明 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **API响应完成 -> Header发起** | 13 | 0.002302 | 0.002181 | 0.003238 | 0.001713 | 0.004460 | 首个 RPC 发起准备时间 |
| **API响应完成 -> Header完成** | 13 | 0.004121 | 0.003642 | 0.006290 | 0.003129 | 0.006445 | 首包区块状态确立时间 |
| **API响应完成 -> Capture启动** | 13 | 0.000261 | 0.000269 | 0.000310 | 0.000201 | 0.000314 | 进程调度响应时间 (~0.26ms) |
| **API响应完成 -> 全流程捕获完成** | 13 | 0.028334 | 0.016540 | 0.071032 | 0.012644 | 0.095389 | 总体捕获端到端实测时延 |
| **无 AMM 基础 8-RPC 组** | 10 | 0.016421 | 0.015492 | 0.022385 | 0.012644 | 0.023446 | 仅做 Quoter/Nonce/余额核验 |
| **带 AMM 深度单组 (扩展单)** | 3 | 0.068048 | 0.054677 | 0.091318 | 0.054076 | 0.095389 | 增加 17~27 个 AMM RPC 轮询 |

> **定量换算（禁止形容词）**：
> 带 AMM 深度单组平均耗时 0.068048s vs 无 AMM 组平均耗时 0.016421s，实测额外耗时差值确凿为 **+0.051627s**（增长 3.14 倍）。

---

## 五、 Primary 独立核验与对账认证

严格核对 `T009_primary_nodepaired_prefix_independent_check.json`：
1. **源哈希严格对齐**：文件声明的 `source_sha256 = d903eafbc3832144fc6a723979c7894dbf3fd457f0e28952af4da4b86b54f8c9`，与 `order_captures.jsonl` 实测哈希 100% 一致。
2. **权威认证结果**：
   - 权威确证有效清晰订单 (Clear): **8 笔**
   - 权威确证失效订单 (NonceUsed / InvalidNonce `0x756688fe`): **5 笔**
   - 权威确证解析成功 (Resolved): **8 笔**
   - 权威确证 AMM 深度包含订单: **3 笔**
3. **链上成交事实印证**：
   结合 `T009_primary_node_prefix_fill_1353Z_independent_check.json`：
   - 8 笔 Clear 订单在观测执行时刻链上尚未被填（`fill_minus_query_blocks > 0`，差值范围 +1 至 +19 区块），属于有效待撮合单；
   - 5 笔失效订单在观测时刻前已被链上提前成交（`fill_minus_query_blocks < 0`，差值范围 -1 至 -8 区块），节点向官方 Quoter 发起查询时直接被合约以 `0x756688fe` (InvalidNonce) revert 拦截。

---

## 六、 判据退化自检与隔离审计

| 指标对象 | 实测样本量 $n$ | 最小门槛阈值 | 退化判定状态 | 总裁决准入状态 | 处置决定与原因 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **总体订单量** | 13 | 5 | `VALID_NON_DEGENERATE` | 允许参与总裁决 | 样本量 13 >= 5，具备统计效力 |
| **Resolved 订单量** | 8 | 5 | `VALID_NON_DEGENERATE` | 允许参与总裁决 | 样本量 8 >= 5，具备清晰撮合统计效力 |
| **API 轮询量** | 1,102 | 10 | `VALID_NON_DEGENERATE` | 允许参与总裁决 | 充分覆盖 1,101 秒时间窗口 |
| **AMM 深度扩展档** | 3 | 5 | `DEGENERATE` | **排除出总裁决** | 样本量 3 < 5，标记小样本退化，不得混入主结论 |

---

## 七、 窗口生命周期、未知区间与停止原因

- 计划启动时刻: `1791465951.9326377`
- 计划截止时刻: `1791469551.9326377`（计划窗口时长 3,600.0s）
- 最后实际活动时刻: `1791467053.1230900`
- 实际已观测时长: `1,101.190452s`（占规划时长的 30.59%）
- **未观测未知区间 (Unmonitored Gap)**: **2,498.809548s**（约 41.65 分钟）
- **停止原因定量判定**:
  - 订单数未达上限（实测 13 < 100）
  - RPC 次数未达上限（实测 165 < 5,000）
  - 停止时刻未达规划截止时刻（已观测 1,101.19s < 3,600.0s）
  - 判定结论：属于外部守护策略主动发起的提前 Health stop 离场，未观测区间如实标注，不臆测后续数据。

---

## 八、 自动化测试套件与覆盖

自动化测试套件位于 `tests/test_t009_node_window_timing.py`，执行命令：
```bash
pytest -v -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all tests/test_t009_node_window_timing.py
```
覆盖用例包含：
1. `test_safe_clock_diff_same_domain`: 同域时间戳安全相减；
2. `test_safe_clock_diff_cross_machine_rejected`: 跨时钟域相减拦截反例；
3. `test_detect_degeneracy_zero_sample`: 零样本分母退化反例；
4. `test_detect_degeneracy_small_sample`: 小样本退化隔离反例；
5. `test_detect_degeneracy_sufficient_sample`: 充足样本放行验证；
6. `test_compute_percentiles`: 分位数统计精度验证；
7. `test_format_metric_with_delta`: 禁止形容词、必须带数值与差值验证；
8. `test_counterexample_unverified_primary_check`: 未核准 Resolved 翻转反例；
9. `test_counterexample_zero_orders_degeneracy_flip`: 零订单裁决翻转反例；
10. `test_real_rpc_accounting_no_reserved_budget`: 真实连续 RPC (165) 覆盖预算验证；
11. `test_real_evidence_execution`: 生产环境全量端到端账本对账与文件产出验证；
12. `test_no_unjustified_adjectives`: 报告无孤立定性形容词检查。

测试结果：**12 passed in 0.05s**（100% 通过）。
