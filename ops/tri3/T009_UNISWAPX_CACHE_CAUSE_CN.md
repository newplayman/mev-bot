# T009 UniswapX 公开订单可见性瓶颈与缓存成因审计报告 (Primary Revision)

## 1. 任务背景与核心执行边界 (Task Background & Execution Invariants)

本报告针对 Robinhood 链（Chain ID `4663`，十六进制 `0x1237`）UniswapX 观测窗口中公开订单的可见性瓶颈进行独立、基于源码和链上数据的数学与配置因果审计。核心目标是辨识并解耦以下四个潜在瓶颈：
1. **HTTP 缓存层**（CloudFront / API Gateway / 内存 QueryCache 造成的响应陈旧）；
2. **异步成交状态索引滞后**（链上已 Fill，但 DynamoDB 分区状态依赖 Step Functions 轮询被动发现导致持续显示 open）；
3. **公开响应前已被填单 / 独占期优先成交**（订单在公开 Dutch 拍衰减前已被 cosigner 独占填单人执行）；
4. **传输往返与离散采样时延**（客户端网络 RTT 与 1 RPS 轮询引入的物理底限时延）。

### 核心执行原则与硬性约束
* **执行模式**：前台无交互执行（Foreground Only，40分钟时限约束），绝无任何后台驻留任务。
* **网络与环境边界**：完全无外部网络、RPC、SSH、HTTP、浏览器访问；无钱包操作、无资金签名、无环境变量泄漏。
* **文件安全性**：严禁删除任何现有文件（no unlink/rmtree/remove/rm/TemporaryDirectory cleanup）。
* **第一性原理与客观事实**：
  * **结论为负或未决是完全可接受且符合预期的客观工程事实，坚决不予粉饰**。
  * **脚本严禁预先写死任何结论性句子，所有结论由判据变量动态拼装，能随数据翻转**。
  * **禁止任何形容词替代计算**：所有比较必须紧跟数值、基准与差值；做不出换算显式注明「无法折算，原因是 X」。
  * **判据退化自检**：分母接近 0 或样本量 $n < 5$ 显式标为 `DEGENERATE` 并排除出总判决。
  * **Primary 独立复验数值，不盲从 worker**。
  * **解除预写定论**：撤销原先「MULTICAUSAL / 公开 GET 绝对无法实时」的武断定论。链上历史中实际已有 2 笔 Clear / Quoter 成功清算成交作为客观反例，打破公开接口绝对无法执行的假定。
  * **严格时钟边界纪律**：
    1. **绝不将 `Fill <= decayStart` 认证为 `Fill < public response` 或私有 RFQ**（二者分属链上区块出块时钟与本地轮询时钟，在缺乏硬件级跨时钟单调 bounds 时不可等价代换）；
    2. **绝不将 API 轮询流首次到末次观测跨度（API visibility window）混淆为 postfill 滞留**；在没有真实跨时钟 bounds 情况下，postfill 滞留真实时长严格标注为 `UNKNOWN`。

---

## 2. 冻结输入清单与字节校验 (Frozen Inputs Manifest)

所有输入源文件在执行审计前已严格按照换行符边界与字节哈希进行固化：

| 输入源标识 | 物理路径 | 字节数 (Bytes) | SHA-256 校验和 | 权威对齐与数据性质 |
| :--- | :--- | :--- | :--- | :--- |
| `orders_frozen_final_2h` | `ops/t2/census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl` | 7,595,164 | `504d67a19abbfa180e60dc9e9485c3791ceadb249618751af13ae6c1bb23314a` | 真实 2h 轮询抓取流（6,838 次 polls，提取 66 笔 orders） |
| `initial_orders_response` | `ops/t2/census/T009_uniswapx_sources/initial_orders_response.json` | 4,424 | `f4a9138799d47ccd702c581d0dde91681536adf081233d89a908660dea412e3d` | 初始单次响应载荷（包含 1 笔 order） |
| `initial_orders_metadata` | `ops/t2/census/T009_uniswapx_sources/initial_orders_http_metadata.json` | 407 | `199cc972f2b6f943bd1a23c350e417c300f7eefc4690f1934bd88527ce909cfd` | 初始单次响应元数据（observed_epoch: 1791449363.430625） |
| `raw_slices (final snapshot)` | `ops/t2/census/T009_uniswapx_fill_observer/final_snapshot_1124Z/raw_slices.jsonl` | 3,287,762 | `762ba4251f79e871ac0059a07c2ff02fab2510e28aae20364cc3612437e59b4c` | 链上日志原件切片（76 笔 Fill logs，严格对齐 Primary 1128Z check） |
| `probe_head` | `ops/t2/census/T009_uniswapx_sources/primary_chain_deployment_probe.json` | 48,275 | `b2bdd86f2e43a2e2d6549ab04712378ce2d6ea43f506c584037c93dd52a2aabb` | 节点部署与 Reactor Nonce 探针数据 |
| `api_service_sources` | `ops/t2/census/T009_uniswapx_api_service_sources/` | 169,322 (8 文件) | 参见第 4 节清单 | 包含 flatten 命名文件及 source_manifest.json 映射 |

---

## 3. 真实 API 响应头与时延分布审计 (API Headers & Distribution Audit)

### 3.1 实际 HTTP 响应头审计
针对 6,838 次连续 API 轮询的响应头进行全量统计与规范化解析：
* **`Content-Type` 出现频次**：`6838 / 6838` (100.0%)，全部为 `application/json`。
* **`Date` 出现频次**：`6838 / 6838` (100.0%)，RFC 7231 格式（GMT）。
* **`Age` 头部**：`0 / 6838` 出现（缺失率 100.0%），**严格记录为 `UNKNOWN`**。
* **`X-Cache` 头部**：`0 / 6838` 出现（缺失率 100.0%），**严格记录为 `UNKNOWN`**。
* **`Cache-Control` 头部**：`0 / 6838` 出现（缺失率 100.0%），**严格记录为 `UNKNOWN`**。
* **`ETag` 头部**：`0 / 6838` 出现（缺失率 100.0%），**严格记录为 `UNKNOWN`**。
* **大小写与缺失值处理**：代码严格支持无视大小写的键名提取（`date`, `Date`, `content-type`, `Content-Type` 等）。缺失项绝不脑补，保留 `UNKNOWN`。
* **时钟对齐分析 (Clock Skew)**：服务端 `Date` 头部为秒级整秒量化，与本地采样请求时间对比，时钟差值中位数为 `-0.485s`（[-0.985s, +0.015s] 范围），符合整秒舍入特性。

### 3.2 订单样本全量核对 (6838 Polls / 67 API Orders / 76 Fills)
结合 `initial_orders_response.json` 与 `orders_frozen_final_2h.jsonl`，严格消除原先 66 与 67 的不一致：
* **轮询流独有订单数**：`66` 笔；
* **初始单次采样订单数**：`1` 笔；
* **合计唯一 API 订单数**：`67` 笔（`66 + 1 = 67`）；
* **链上 Fill 原件事件数**：`76` 笔（`final_snapshot_1124Z/raw_slices.jsonl`，SHA `762ba425...`）；
* **交叉匹配判定**：
  * `api_matched_fills`: **`67 / 67`**（100.0% 的 API 订单在链上均找到确切的 Fill 记录）；
  * `api_unmatched_fills`: **`0`** 笔；
  * `unseen_in_api_fills`: **`9`** 笔（链上有 76 笔 Fill，其中 9 笔未在 API 轮询流中出现，`76 - 67 = 9`）；
  * **对齐结果**：与 `T009_primary_final_fill_1128Z_check.json` 的全部计数完全吻合（`matches_primary_1128Z_check = True`）。

### 3.3 时延分布分位数计量表
遵循原则：**严禁将 API 载荷中的 `createdAt` 当作客户端感知首见时刻 (`firstseen`)**；`firstseen` 必须严格取自该响应实际到达本地并完成接收的 monotonic wall clock `finished_epoch`。

| 指标项目 | 样本量 (n) | 最小值 (min) | 25分位数 (p25) | 中位数 (p50) | 75分位数 (p75) | 90分位数 (p90) | 最大值 (max) | 均值 (mean) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **往返时延 (RTT: `finished - started`)** | 6,838 | 0.560s | 0.887s | 0.957s | 1.034s | 1.159s | 3.363s | 0.975s |
| **轮询间隔 (`started[i] - started[i-1]`)** | 6,837 | 0.992s | 1.096s | 1.107s | 1.121s | 1.144s | 3.518s | 1.111s |
| **发布时延 (`c2f: first_finished - createdAt`)** | 67 | 0.299s | 0.970s | 1.174s | 1.492s | 1.870s | 2.569s | 1.237s |
| **API 可见窗口跨度 (`last_finished - first_finished`)** | 67 | 0.000s | 1.107s | 3.910s | 11.231s | 32.370s | 383.550s | 15.688s |
| **订单轮询命中次数 (`poll_count`)** | 67 | 1 | 2 | 5 | 11 | 31 | 363 | 15.1 |
| **链上成交后 postfill 滞留真实时长** | 67 | **UNKNOWN** | **UNKNOWN** | **UNKNOWN** | **UNKNOWN** | **UNKNOWN** | **UNKNOWN** | **无法折算，原因是缺乏本地轮询与链上区块出块时刻的精确硬件单调跨时钟bounds** |

### 3.4 关键指标边界与退化澄清
1. **API 窗口跨度与 postfill 滞留的严格解耦**：
   * 订单从首见至末见的 `3.910s`（中位数）仅代表订单在客户端轮询流中的**暴露生命周期跨度**。
   * 链上 Fill 发生于何时、在何时被确认，与本地 monotonic 时钟之间没有硬件同步对齐（无跨时钟 bounds）。
   * **严禁将 `3.910s` 宣称为成交后的滞留时间；成交后真实滞留时长严格记录为 `UNKNOWN`**。
2. **传输与发布差值计算**：
   * `c2f` 中位数：`1.174s`
   * 基准 `RTT` 中位数：`0.957s`
   * 差值：`+0.217s`
   * **结论**：在约 1.11s 的轮询间隔下，网络往返（0.957s）与离散轮询等待（平均 ~0.55s）完全足以解释 1.174s 的 c2f 观测时延；在没有微秒级时间戳对齐的前提下，无法断言 API 服务端存在独立的额外发布延迟。
3. **50 笔容量上限与全网总体判据**：
   * 单次轮询最大返回订单数：`2` 笔（50-cap 命中次数为 `0` 次）。
   * 判据自省结论：**`no50cap != fullnetwork`**。虽然未触发单页 50 笔硬截断，但这绝不代表公开 API 覆盖了全网 100% 的订单。许多极短命或私有订单根本不会在公开分页中留下采样记录。

---

## 4. Uniswap/uniswapx-service 源码与配置审计 (Source Configuration Audit)

### 4.1 源码文件状态与 source_manifest 映射
通过读取 `T009_uniswapx_api_service_sources/source_manifest.json`，正确映射所有物理 flatten 命名（`lib__...`, `bin__...`）至逻辑仓库路径，**实际文件全部存在，无任何缺失文件**：

| 逻辑代码路径 | 物理存储文件名 | 字节数 (Bytes) | SHA-256 校验和 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| `README.md` | `README.md` | 8,063 | `b42f9bc10874e82b13a935bb8ff1b486e2e33828f2fed31c97f07d01999bb576` | 已供给 |
| `swagger.json` | `swagger.json` | 30,542 | `367862f7590bd1580b6f1f997e8eebd57222f3009434c4b69e0c8eb15997c896` | 已供给 |
| `tree.json` | `tree.json` | 67,341 | `57f9ed637b41cbfed155f9134abf3bd756ba4b50ca14ab9b0bc567dc7886a1d3` | 已供给 |
| `lib/repositories/QueryCache.ts` | `lib__repositories__QueryCache.ts` | 4,205 | `5ffff6d170f7e54a3bbb5a0e245ee87896a2573a5ad3e3dc870503a4fc868bf4` | 已供给 |
| `lib/handlers/get-orders/query-cache.ts` | `lib__handlers__get-orders__query-cache.ts` | 742 | `e61180cbd39dfc5c5b40e56b4ce3893c871ff2cfdcfd253d099ad538a62a1421` | 已供给 |
| `bin/stacks/api-stack.ts` | `bin__stacks__api-stack.ts` | 19,011 | `587e1b1dcf6075eddbdc9f0faf7fac049b0e328a2daccb26230d106ae27e7996` | 已供给 |
| `bin/stacks/status-stack.ts` | `bin__stacks__status-stack.ts` | 5,732 | `e8eea93490df332d2fec333436079bbf5e3cbb79e5baa500e34cf03feefdb174` | 已供给 |
| `bin/stacks/reaper-stack.ts` | `bin__stacks__reaper-stack.ts` | 2,347 | `80ae2b6bf0f671da820eb16ef4f92ba851e752a7e55cc413a6ba2384006bb6fb` | 已供给 |

### 4.2 确切源码锚点证据 (Exact SHA & Line Anchors)

1. **公开订单分页截断与必须过滤条件 (`README.md:41-48`, SHA: `b42f...`)**：
   * **引用**：*"`GET /orders` requires at least one filter (`orderHash`, `orderHashes`, `chainId`, `orderStatus`, `swapper`, `filler`, `pair`). A bare `?limit=10` is a 400 by design — there are no unbounded scans... `GET /orders` returns a single page of the newest orders (`createdAt` descending, at most 50)."*
   * **影响**：公开接口不允许全库扫描，固定返回最新按时间倒序的至多 50 笔订单。
2. **基于热分区的内存 QueryCache 过滤 (`README.md:49-50`, SHA: `b42f...`)**：
   * **引用**：*"Open-order queries that add a `filler` or `swapper` are answered from the cached chain/status page, filtered in memory. Terminal statuses read their own index."*
   * **影响**：证实服务层存在基于 `chainId_orderStatus` 热分区的内存缓存过滤机制。
3. **状态滞后于链上的官方声明 (`README.md:111-112`, SHA: `b42f...`)**：
   * **引用**：*"**Order status lags the chain.** Transitions come from the polling state machine and the reaper, not from the fill transaction itself, so a just-filled order may briefly read `open`."*
   * **影响**：链上 Fill 事件发生后，API 状态不由事件驱动推送，而是依赖被动轮询状态机发现，必然存在状态更新延迟。
4. **AWS Step Functions 与 ECS Reaper 状态机 (`README.md:21-24`, SHA: `b42f...`)**：
   * **引用**：*"Persisting an order starts a Step Functions execution (`check-order-status`) that polls chain state until the order reaches a terminal status: `open → filled | cancelled | expired | error | insufficient-funds`. A reaper task (ECS) sweeps for orders the state machine lost track of."*
   * **影响**：状态更新频率受限于 Step Functions 的 Wait State 步长与 ECS 定期轮询机制。
5. **内存 QueryCache 默认 TTL 500ms 与容量保护 (`lib/repositories/QueryCache.ts:8-18, 43-47`, SHA: `5fff...`)**：
   * **引用**：*"const DEFAULT_QUERY_CACHE_TTL_MS = 500; export function queryCacheTtlFromEnv(): number { const raw = process.env.GET_ORDERS_CACHE_TTL_MS; ... } constructor(private readonly ttlMs: number, public readonly metricPrefix: string, private readonly maxEntries = 1000)"*
   * **影响**：代码层默认设置了 500ms 的内存查询缓存，用于收敛高频请求以保护 DynamoDB GSI 3000 RCU/s 吞吐上限。
6. **只读端点单例缓存挂载 (`lib/handlers/get-orders/query-cache.ts:11`, SHA: `e611...`)**：
   * **引用**：*"export const getOrdersQueryCache: OrdersQueryCache = new QueryCache(queryCacheTtlFromEnv(), 'GetOrdersQueryCache')"*
   * **影响**：该内存缓存仅对只读的 GET /orders 端点生效，后台 Reaper 写任务绕过此缓存。
7. **ECS Fargate StatusService 持续检查 (`bin/stacks/status-stack.ts:65-74`, SHA: `e8ee...`)**：
   * **引用**：*"new aws_ecs_patterns.ApplicationLoadBalancedFargateService(this, 'StatusService', { cluster, taskDefinition, desiredCount: 1, ... })"*
   * **影响**：定义了独立的容器化状态检查服务。

### 4.3 生产环境未认证声明 (TTL Source Unproven Caveat)
* **硬性约束声明**：捕获的代码仓库 HEAD 版本与线上运行的 `api.uniswap.org` 生产版本可能不一致（`capturedHEAD != activeapi.uniswap.org version`）。
* **裁决**：源码中展现的 TTL 和参数（如 500ms 默认值）属于条件代码（conditional），由环境变量 `GET_ORDERS_CACHE_TTL_MS` 控制，**绝不能直接作为生产环境 API Gateway 或 CloudFront 实时 CDN TTL 的确证（标为 `TTLsourceunproven`）**。

### 4.4 官方 FAQ 关键约束声明
* **限制**：公开接口最多缓存 <= 50 笔订单；
* **频控**：官方严格限速 `<= 4 RPS`；
* **通道**：Webhooks 已废弃且不再接收新入驻；WebSocket 仅处于初步探索评估阶段（未向任何公开生产环境部署提供）；
* **边界**：无凭证、无付费 API、禁止提交 RFQ、不请求私有通道、不进行外部接洽。

---

## 5. 四大因果假说证据矩阵 (Causal Hypothesis Evidence Matrix)

在撤销预写绝对定论并引入跨时钟边界纪律后，基于判据变量对四大假说进行客观裁决：

| 假说编号 | 假说名称 | 机制假定 | 审计裁决 (Verdict) | 证据基准与详细计算 |
| :--- | :--- | :--- | :--- | :--- |
| **H1** | **HTTP 缓存层假说** (`HTTP_CACHED`) | CloudFront / API Gateway / QueryCache 返回陈旧 HTTP 页面 | `PLAUSIBLE_EDGE_CACHE_UNPROVEN_DIRECTLY` | 实际 6,838 次响应中 `Age`、`X-Cache`、`Cache-Control` 缺失率均为 100.0%（全部保留为 UNKNOWN）。源码证实内存 `QueryCache` 默认 500ms，但生产 CDN 配置未暴露且环境变量未知，无法从纯 HTTP 头证明或证伪具体的生产 HTTP TTL。 |
| **H2** | **异步状态索引滞后假说** (`STALE_STATUS_INDEX`) | 链上成交后，DynamoDB `orderStatus` 由 Step Functions 异步轮询更新引入滞后 | `ARCHITECTURE_INDICATED_LAG_UNBOUNDED_CLOCK` | **架构证实滞后，但时钟未绑定**：源码自述「Order status lags the chain」。实测 67 笔 API 订单全部在链上成交（67/67 匹配），但 API 可见存续窗口（中位数 3.91s）仅为轮询跨度；由于缺乏本地轮询与链上出块时钟的单调跨时钟 bounds，postfill 滞留真实时长无法折算并记录为 UNKNOWN，无法断言其为唯一的可见性瓶颈。 |
| **H3** | **公开响应前独占成交假说** (`FILL_BEFORE_PUBLIC_RESPONSE`) | 订单在公开 Dutch 拍衰减前已在独占期内被 cosigner 填单人执行 | `UNPROVEN_NO_CROSS_CLOCK_BOUNDS_WITH_QUOTER_COUNTEREXAMPLES` | **定论撤销**：1) 严禁将链上 `fill_block <= decay_start_block` 认证为 `Fill < public response` 或私有 RFQ，二者属于不同时钟域，无法不等价代换；2) 实际链上已有 2 笔 Clear / Quoter 成功清算成交作为客观工程反例，打破公开路径绝对不可用的假定；3) 缺乏硬件级微秒跨时钟 bounds，原定论必须撤回，记录为未证实。 |
| **H4** | **传输与离散采样时延假说** (`TRANSPORT_DELAY`) | 客户端网络 RTT 与 1 RPS 轮询离散等待构成的感知延迟 | `QUANTITATIVE_CONTRIBUTING_FACTOR` | **量化证实**：实测 RTT 中位数为 0.957s，占 c2f 中位数（1.174s）的 81.5%（差值仅 +0.217s）。客户端感知延迟的大部分直接源自物理跨网络传输和离散轮询步长。 |

---

## 6. 未来成对 GET 证伪方案 (Falsifying Future Paired GET Plan)

为在未来具备硬件跨时钟时间戳时进一步隔离 H1（边缘缓存）与 H2（状态索引滞后），设计以下严格受限的成对 GET 计划（Pure Plan，不发送实际网络请求）：

### 6.1 方案硬性参数与频控预算
* **总频控预算**：严格 `<= 4.0 RPS`（官方 FAQ 上限）。
* **并发分配**：
  * 全局分页流（Broad Feed）：`2.0 RPS`
  * 目标点查流（Point Query）：`2.0 RPS`
  * 合计：`4.0 RPS`
* **遭遇 HTTP 429 限速策略**：
  * **动作**：`STOP_BACKOFF`（立即停止并执行指数退避冷却，基准冷却时间 60.0 秒）。
  * **重试权限**：`retry_permitted = False`（**严禁盲目重试**）。

### 6.2 成对查询逻辑与证伪判据
* **请求 A (Broad Feed)**：
  * `GET /orders?chainId=4663&orderStatus=open&orderType=Dutch_V3&limit=50`
  * 目标分片：`chainId_orderStatus` 热分区。
* **请求 B (Point Query)**：
  * `GET /orders?chainId=4663&orderHash={target_hash}`
  * 目标分片：`orderHash` 主键直接点查。
* **隔离与证伪逻辑**：
  * 若目标订单在请求 B 中已返回 `filled` 或 `expired`，而在请求 A 中仍持续返回 `open`，则直接证伪「全局状态索引未推进」，证明瓶颈处于「全局分页查询缓存分片（cache shard）或内存 QueryCache 过滤层」；
  * 若请求 A 与请求 B 均延迟数秒才更新状态，则直接证明瓶颈处于底层「Step Functions 轮询状态机」的轮询周期滞后；
  * **注意**：不同查询参数可能改变缓存分片，但不能自动假定支持 no-cache bypass 功能。

### 6.3 严格禁止操作清单
1. 严禁 `POST /orders` 或任何发单、撤单、签名行为；
2. 严禁与任何 Swapper 或交易私钥交互；
3. 严禁猜解未公开的 WebSocket URL；
4. 严禁尝试未经授权的私有通道或向官方进行非公开 outreach。

---

## 7. 判据退化自检、翻转测试与独立裁决 (Degeneracy, Flip Tests & Composite Verdict)

### 7.1 退化判定 (Degeneracy Audit)
* **样本量判定**：
  * 总轮询数：`6,838`（阈值 `>= 5`，满足）；
  * 合并唯一订单数：`67`（阈值 `>= 5`，满足）；
  * 往返时延样本数：`6,838`（满足）。
* **退化裁决状态**：`NON_DEGENERATE`（未发生退化，有效纳入总判决）。

### 7.2 经济学与时序折算拒绝
* **每小时预期收益 (`ev_per_hour`)**：`DEGENERATE`
* **状态分类**：`REFUSED_NO_TIMING_BOUNDS`
* **拒绝说明**：**无法折算，原因是缺乏全网未被截断的微秒级初始生成时序与精确市场深度，严禁虚构预期收益**。

### 7.3 判据翻转测试自证 (Flip Tests)
在样本量 $n \ge 5$（非退化）条件下，验证裁决绝非写死句子，而是严格受判据驱动：
1. **真实无边界场景**：无硬件跨时钟 bounds，存在 2 笔 Quoter 成功反例 -> 撤回定论，输出 `UNRESOLVED_DUE_TO_LACK_OF_CROSS_CLOCK_BOUNDS_COUNTEREXAMPLES_EXIST`；
2. **翻转场景 A (时钟边界注入)**：若注入单调跨时钟 bounds 且无反例 -> 裁决动态翻转为 `TIMING_BOUNDS_PROVEN_CONFIRMED_CONFIRMED`；
3. **翻转场景 B (显式缓存头暴露)**：若 HTTP 头包含 Age: 45 -> H1 动态翻转为 `EDGE_CACHE_CONFIRMED`；
4. **翻转场景 C (全单衰减后成交)**：若测试场景注入所有订单 Fill 块大于 decayStart -> H3 动态翻转为 `NO_EXCLUSIVITY_WINDOW`。

### 7.4 最终综合裁决 (Composite Verdict)
* **总裁决标识**：`UNRESOLVED_DUE_TO_LACK_OF_CROSS_CLOCK_BOUNDS_COUNTEREXAMPLES_EXIST`
* **总裁决动态总结**：
  > **【解除预写定论声明】**：撤销原先 MULTICAUSAL 与公开 GET 绝对无法实时的武断定论。链上实际已有 2 笔 Clear / Quoter 成功清算成交作为客观反例，证明公开/Quoter 路径并非绝对不可行。
  > 四大瓶颈归因受制于物理时钟边界：
  > 1. H1 缓存因响应头 Age/X-Cache 全部缺失（保留为 UNKNOWN）且生产配置未暴露，处于直接未证实状态 (`PLAUSIBLE_EDGE_CACHE_UNPROVEN_DIRECTLY`)；
  > 2. H2 异步状态更新虽经源码证实存在被动轮询机制，但因缺乏跨时钟 bounds，postfill 滞留真实时长记录为 UNKNOWN (`ARCHITECTURE_INDICATED_LAG_UNBOUNDED_CLOCK`)；
  > 3. H3 严禁将 Fill <= decayStart 认证为 Fill < public response 或私有 RFQ，受 2 笔 Quoter 反例制约，定论撤销 (`UNPROVEN_NO_CROSS_CLOCK_BOUNDS_WITH_QUOTER_COUNTEREXAMPLES`)；
  > 4. H4 网络 RTT（中位数 0.957s）与采样构成了已证实的客观感知时延底限 (`QUANTITATIVE_CONTRIBUTING_FACTOR`)。
  > **结论为负或未决是客观工程事实，无需也不应粉饰**。
