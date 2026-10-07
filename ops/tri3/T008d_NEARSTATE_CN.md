> 二级验收更正：下文 worker 原报告为原始交付记录，任何原裁决措辞不作最终结论。T008a 的费率→tickSpacing表（含2500→50）仅是条件几何假设，未经本批链上认证；最近可初始化边界也不代表实际已初始化tick。Swap事件L不能排除后续Mint/Burn，实际有限执行EV全部UNKNOWN，文件存在不能变成证明。T008c没有资产源码输入，已证候选0不是已证路线不存在；38个周期资产保持UNKNOWN。T008d实际最多20次RPC（含初末head），只有初末head，未逐调用测head/未做重组核对；块头缺失不算可读，1s/90s预算不可放宽。实际结果与主验见artifacts/ops/t2/census/REPORT-T008*.md。

# T008d 近块历史状态可用性测量设计与只读探测驱动（NEARSTATE）

## 1. 任务背景与边界界定

在前期 T005e 历史状态方案（`T005_HISTORICAL_STATE_PLAN_CN.md`）与 T004 严格 fork 验证中，已确认底层节点采用路径方案（path scheme，`archive=false`），其全历史归档状态并不具备全盘可查能力（T004 中固定块 82619249 出现 `historical state unavailable` 失败）。

根据任务指令要求：
1. **不重试严格归档 fork（strict archive fork），亦不变更现有节点配置或重启 Nitro**；
2. **Agent 严格禁止直接访问真实网络、RPC 或 SSH**，主代理将在代码审核与验收通过后，在独立 U26D 环境中作为 primary collector 执行；
3. **针对近块有限深度**：选取具体固定区块号 $N$ 及 6 个候选近块偏移量：
   $$\text{offsets} \in \{0, 1, 8, 32, 64, 127\}$$
   对应区块集合：$\{N, N-1, N-8, N-32, N-64, N-127\}$。
4. **有限范围与非保证声明**：本次探测仅度量在极小池样本（2 个真实 Uniswap V3 池）与单次采样时间窗口下的近块状态可读性，**绝对不将测得的可读性标注为 128 块保留保证（retention guarantee 128）**。

---

## 2. 只读驱动（Driver）安全规格与护栏约束

探测驱动实现于 [`ops/tri3/t008_nearstate_probe.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-nearstate/ops/tri3/t008_nearstate_probe.py)，严格遵循以下安全约束：

### 2.1 端点与方法白名单
* **唯一允许目标 URL**：精确限定为本地网关 `http://127.0.0.1:18600`。任何其他 URL（包括直接访问 8545/8547 等原始端口）均在客户端初始化阶段被 `GuardViolationError` 拒绝。
* **唯一允许 RPC 方法集合**：
  $$\mathcal{M}_{\text{allowed}} = \{\text{"eth\_blockNumber"}, \text{"eth\_getBlockByNumber"}, \text{"eth\_call"}\}$$
  任何其他 RPC 方法（如 `eth_sendRawTransaction`, `eth_getBalance`, `debug_*` 等）均被拦截并报错。

### 2.2 强制实时健康护栏与 P4 暂停闸门
* **P4 暂停文件（--pause-file）**：每次向上游发起调用前均同步检查 pause 文件。若检测到文件存在，驱动立即调用 `sys.exit(42)` 终止进程，绝不执行自动恢复（no auto restore）。
* **实时 1 秒健康状态文件（--health-file）**：
  * 文件必须包含有效 JSON 字典及数值时间戳（`timestamp_wall` 或 `timestamp`）；
  * 时间戳非数值（如 NaN、inf、布尔值）立即判定失效；
  * 时间戳超前当前系统时钟超过 0.5 秒判定异常；
  * 时间戳滞后当前系统时钟超过 1.0 秒（$\Delta t_{\text{age}} > 1.0\,\text{s}$）判定过期（stale）；
  * 若 `fail_closed == True` 或 `healthy != True`，在发向上游网络前严格**前置闭锁（fail-closed before upstream）**，拦截请求并记录节点不健康。

### 2.3 状态覆盖与参数限制
* **严格禁止 State Override**：`eth_call` 参数长度必须严格等于 2（`[tx_dict, block_param]`），严禁传入第 3 个参数（即 state override 字典）；`tx_dict` 内部严禁包含 `stateOverride` 或 `blockOverrides` 相关键值。
* **精确选择器匹配**：`tx_dict["data"]` 必须以精确 Uniswap V3 `slot0()` 选择器 `0x3850c7bd` 开头。

### 2.4 调用总量与墙上时钟预算
* **池选取（来自 T005 basis manifest 真实 Canonical Uniswap V3 池）**：
  1. 池 A：`0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`（WETH/USDG，fee=100）
  2. 池 B：`0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a`（WETH/USDG，fee=500）
* **最大状态调用预算**：
  $$\le 2 \text{ pools} \times 6 \text{ offsets} = 12 \text{ state calls}$$
  连同区块 Header 查询（6 次）及初始 head 查询（1 次），总调用量不超过 19 次。
* **有限墙上时钟预算**：总执行时钟严格受限于 90.0 秒（`MAX_WALL_BUDGET_S = 90.0`），无调用频率上限（no frequency cap），超时立即中断并抛出 `WallBudgetExceededError`，严禁死循环或无限重试。

---

## 3. 精确 7-Word slot0() ABI 解码器与数据校验

Uniswap V3 `slot0()` 返回编码为 ABI 标准的 7 个 32-byte 单词（共 224 字节，448 个十六进制字符）：

| 序号 | 字段名称 | 类型 | 校验与范围要求 |
|---|---|---|---|
| Word 0 | `sqrtPriceX96` | `uint160` | $[0, 2^{160}-1]$，有效状态要求 $> 0$ |
| Word 1 | `tick` | `int24` | 256 位补码转带符号整数，合法范围 $[-887272, 887272]$ |
| Word 2 | `observationIndex` | `uint16` | $[0, 2^{16}-1]$ |
| Word 3 | `observationCardinality` | `uint16` | $[0, 2^{16}-1]$ |
| Word 4 | `observationCardinalityNext` | `uint16` | $[0, 2^{16}-1]$ |
| Word 5 | `feeProtocol` | `uint8` | $[0, 255]$ |
| Word 6 | `unlocked` | `bool` | 最低有效字节必须严格为 $0$（False）或 $1$（True） |

若返回字节长度不足 448 字符、十六进制无法解析、`sqrtPriceX96 == 0` 或布尔字节异常，解析器明确将其标记为 `DECODE_ERROR` 或 `DECODE_OUT_OF_BOUNDS`，**绝对不将空数据或损坏数据标记为可用，亦不折算为假 0**。

---

## 4. 成功定义与四状态细分模型

为杜绝任何状态伪造（state falsification）与指标粉饰，驱动将调用响应严格细分为四种互斥状态：

1. **`HISTORICAL_AVAILABLE`（历史状态可用）**：
   * 目标区块的 Header 真实存在（含非空 block hash、number、timestamp）；
   * `eth_call` 成功返回，且通过 7-word ABI 精确解码；
   * `sqrtPriceX96 > 0` 且 `tick` 处于有效区间 $[-887272, 887272]$；
   * 记录发起调用时固定的区块号与区块哈希。
2. **`COVERAGE_GAP_PRUNED`（覆盖缺口/历史状态已被剪枝）**：
   * RPC 显式返回历史状态不可用错误（例如包含 `historical state unavailable`, `pruned`, `missing trie node` 等）；
   * 表明该区块处于节点状态剪枝深度之外，清晰归因为覆盖缺口，严禁视为主观失败或状态伪造。
3. **`NODE_UNHEALTHY_FAIL_CLOSED`（节点不健康前置闭锁）**：
   * 向上游发送请求前检测到健康检查失效（如健康文件超时 >1.0s、延迟过高、NaN 等）；
   * 驱动主动前置闭锁拒绝发送，状态归因为节点不健康，不污染网络测量指标。
4. **`UNKNOWN`（未知异常/网络/解码错误）**：
   * 遇到 HTTP 错误（如 403, 502）、RPC 空返回（`"0x"` 或 `null`）或 ABI 解码损坏；
   * 明确保持 `UNKNOWN`，严禁回退至 `latest` 或邻近块伪充结果。

---

## 5. 动态判据组装与退化判据隔离

### 5.1 禁止预先写死结论
驱动输出的 `assembled_conclusion` 字段完全由以下判据变量计算并动态组装：
* 固定基准区块 $N$；
* 探测期间观察到的区块推进跨度 $[N, N_{\text{final}}]$（$\Delta N = N_{\text{final}} - N$）；
* 实际调用数、成功可用数（及占比）、剪枝缺口数（及占比）、节点不健康数（及占比）、未知错误数；
* 结论根据数据变化自动翻转，支持全成功、部分断层、全失败等不同状态的如实汇报。

### 5.2 退化判据显式隔离（DEGENERATE）
当出现以下退化情况时，驱动显式在 `degenerate_reasons` 列表中打标，并从主结论判定中隔离：
* `DEGENERATE: zero_total_state_calls`（总状态调用数为 0，分母无意义）；
* `DEGENERATE: insufficient_offset_sample_size`（评估偏移量样本数 $< 2$）；
* `DEGENERATE: negative_target_block`（计算得到的历史目标区块号 $< 0$）。

---

## 6. 离线注入测试验证汇总

测试套件 [`test_t008_nearstate_probe.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-nearstate/test_t008_nearstate_probe.py) 包含 20 项独立单元与 Mock RPC 测试，测试过程中生成的全部临时 fixtures 均保留在外部 `TMPDIR`（无任何 `unlink`/`rmtree` 删除操作）。

执行结果如下：
```
Ran 20 tests in 0.019s

OK
```

核心检验场景覆盖：
1. **健康检查变异测试**：
   * `timestamp_wall` 注入 `"NaN"` $\rightarrow$ 拦截并上报 `UnhealthyFailClosedError`，上游调用数 $= 0$；
   * 时间戳过期 $1.5\,\text{s} > 1.0\,\text{s}$ $\rightarrow$ 拦截并上报，上游调用数 $= 0$；
   * 时间戳注入布尔值 `True` $\rightarrow$ 拦截并上报，上游调用数 $= 0$；
   * `fail_closed: true` $\rightarrow$ 拦截并上报，上游调用数 $= 0$。
2. **P4 暂停闸门测试**：
   * 检测到 `P4_WINDOW_PAUSE` 文件存在 $\rightarrow$ 进程触发 `SystemExit(42)`，无自动恢复，上游调用数 $= 0$。
3. **安全护栏测试**：
   * 非 `http://127.0.0.1:18600` URL $\rightarrow$ `GuardViolationError`；
   * 非白名单方法（如 `eth_sendRawTransaction`, `debug_*`） $\rightarrow$ `GuardViolationError`；
   * 包含 stateOverride 参数 $\rightarrow$ `GuardViolationError`；
   * 选择器非 `0x3850c7bd` $\rightarrow$ `GuardViolationError`；
   * 状态调用数 $> 12$ $\rightarrow$ `GuardViolationError`；
   * 超出 90s 墙上预算 $\rightarrow$ `WallBudgetExceededError`。
4. **slot0 ABI 解码测试**：
   * 标准 7-word 解码与负数 tick（$[-887272, 887272]$ 内补码还原）正常；
   * 畸变长度、非法 bool 字节（如 `0x02`）均报 `ValueError`；
   * `0x` 空返回或 `sqrtPriceX96 == 0` 分别被标为 `UNKNOWN_NULL_RESULT` 与 `DECODE_OUT_OF_BOUNDS`。
5. **历史状态断层与头部推进测试**：
   * 在偏移量 $\ge 32$ 模拟剪枝错误，准确捕获 `COVERAGE_GAP_PRUNED`（可用数 6，缺口数 6），主结论显示断层差值；
   * 探测期间 head 推进 3 块，准确记录 `head_advancement_observed=True` 与 `head_delta=3`，且确认 `retention_guarantee_128_claimed=False`；
   * 全失败数据下结论动态翻转为可用性 0.00%，无固定粉饰语句。
