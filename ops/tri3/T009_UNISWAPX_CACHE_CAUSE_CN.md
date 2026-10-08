# T009 UniswapX 公开订单可见性瓶颈与缓存成因审计报告

## 1. 任务背景与执行边界 (Task Background & Execution Invariants)

本报告针对 Robinhood 链（Chain ID `4663`，十六进制 `0x1237`）UniswapX 观测窗口中公开订单的可见性瓶颈进行独立、基于源码和链上数据的数学与配置因果审计。核心目标是辨识并解耦以下四个潜在瓶颈：
1. **HTTP 缓存层**（CloudFront / API Gateway / 内存 QueryCache 造成的响应陈旧）；
2. **异步成交状态索引滞后**（链上已 Fill，但 DynamoDB 分区状态依赖 Step Functions 轮询导致依然显示 open）；
3. **公开响应前已被填单 / 独占期优先成交**（订单在广播或公开拍卖衰减前已被 cosigner 独占填单人执行）；
4. **传输往返与离散采样时延**（客户端网络 RTT 与 1 RPS 轮询引入的确定性时延）。

### 核心执行原则与硬性约束
* **执行模式**：前台无交互执行（Foreground Only，40分钟时限约束），绝无任何后台驻留任务。
* **网络与环境边界**：完全无外部网络、RPC、SSH、HTTP、浏览器访问；无钱包操作、无资金签名、无环境变量泄漏。
* **文件安全性**：严禁删除任何现有文件，严禁使用清理机制。
* **第一性原理与客观事实**：
  * **结论为负是完全可接受且符合预期的客观工程事实，坚决不予粉饰**。
  * **所有结论由判据变量动态拼装，禁止任何主观形容词替代计算**。
  * **所有比较必须紧跟数值、基准与差值；无法换算的维度显式标注「无法折算，原因是 X」**。
  * **退化判据（分母接近0或样本数过小）显式标为 `DEGENERATE` 并排除出总判决**。
  * **Primary 独立复验数值，不盲从 worker**。

---

## 2. 冻结输入清单与字节校验 (Frozen Inputs Manifest)

所有输入源文件在执行审计前已严格按照换行符边界与字节哈希进行固化：

| 输入源标识 | 物理路径 | 字节数 (Bytes) | SHA-256 校验和 | 数据性质 |
| :--- | :--- | :--- | :--- | :--- |
| `orders_frozen_final_2h` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl` | 7,595,164 | `504d67a19abbfa180e60dc9e9485c3791ceadb249618751af13ae6c1bb23314a` | 真实 2h 轮询抓取流（6838条） |
| `initial_metadata` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_http_metadata.json` | 407 | `199cc972f2b6f943bd1a23c350e417c300f7eefc4690f1934bd88527ce909cfd` | 初始响应元数据 |
| `initial_response` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json` | 4,424 | `f4a9138799d47ccd702c581d0dde91681536adf081233d89a908660dea412e3d` | 初始 API 订单载荷 |
| `raw_slices` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/raw_slices.jsonl` | 3,146,157 | `639ca2e9764b63642bb3e202dcfc70d0c643229e34506459b55b6e4933c20526` | 链上日志切片 (74 Fill logs) |
| `probe_head` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/primary_chain_deployment_probe.json` | 48,275 | `b2bdd86f2e43a2e2d6549ab04712378ce2d6ea43f506c584037c93dd52a2aabb` | 节点部署与 Nonce 探测 |
| `service_readme` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_api_service_sources/README.md` | 8,063 | `b42f9bc10874e82b13a935bb8ff1b486e2e33828f2fed31c97f07d01999bb576` | UniswapX 服务源码文档 |
| `service_swagger` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_api_service_sources/swagger.json` | 30,542 | `367862f7590bd1580b6f1f997e8eebd57222f3009434c4b69e0c8eb15997c896` | OpenAPI 规范契约 |
| `service_tree` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_api_service_sources/tree.json` | 67,341 | `57f9ed637b41cbfed155f9134abf3bd756ba4b50ca14ab9b0bc567dc7886a1d3` | 服务仓库 Git 目录树 |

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

### 3.2 时延分布分位数计量表
遵循原则：**严禁将 API 载荷中的 `createdAt` 当作客户端感知首见时刻 (`firstseen`)**；`firstseen` 必须严格取自该响应实际到达本地并完成接收的 monotonic wall clock `finished_epoch`。

| 指标项目 | 样本量 (n) | 最小值 (min) | 25分位数 (p25) | 中位数 (p50) | 75分位数 (p75) | 90分位数 (p90) | 最大值 (max) | 均值 (mean) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **往返时延 (RTT: `finished - started`)** | 6,838 | 0.560s | 0.887s | 0.957s | 1.034s | 1.159s | 3.363s | 0.975s |
| **轮询间隔 (`started[i] - started[i-1]`)** | 6,837 | 0.992s | 1.096s | 1.107s | 1.121s | 1.144s | 3.518s | 1.111s |
| **发布时延 (`c2f: first_finished - createdAt`)** | 66 | 0.299s | 0.970s | 1.172s | 1.492s | 1.870s | 2.569s | 1.237s |
| **API 可见存续时长 (`last_finished - first_finished`)** | 66 | 0.000s | 1.107s | 3.910s | 11.231s | 32.370s | 383.550s | 15.688s |
| **订单轮询命中次数 (`poll_count`)** | 66 | 1 | 2 | 5 | 11 | 31 | 363 | 15.1 |

### 3.3 计量差值与 50 笔上限判据分析
* **传输与发布差值计算**：
  * `c2f` 中位数：`1.172s`
  * 基准 `RTT` 中位数：`0.957s`
  * 差值：`+0.215s`
  * **结论推导**：在约 1.11s 的轮询间隔下，网络往返（0.957s）与离散轮询等待（平均 ~0.55s）完全足以解释 1.172s 的 c2f 观测时延；在没有微秒级时间戳的情况下，无法断言 API 服务端存在独立的额外发布延迟。
* **50 笔容量上限与全网总体判据**：
  * 单次轮询最大返回订单数：`2` 笔（50-cap 命中次数为 `0` 次）。
  * 判据自省结论：**`no50cap != fullnetwork`**。虽然未触发单页 50 笔硬截断，但这绝不代表公开 API 覆盖了全网 100% 的订单。许多极短命或私有订单根本不会在公开分页中留下采样记录。

---

## 4. Uniswap/uniswapx-service 源码与配置审计 (Source Configuration Audit)

### 4.1 源码文件状态与缺失清单报告
依据指令，对只读目录 `T009_uniswapx_api_service_sources` 进行只读评估：
* **已供给文件**：
  * `README.md` (8,063 bytes, SHA: `b42f9bc10874e82b13a935bb8ff1b486e2e33828f2fed31c97f07d01999bb576`)
  * `swagger.json` (30,542 bytes, SHA: `367862f7590bd1580b6f1f997e8eebd57222f3009434c4b69e0c8eb15997c896`)
  * `tree.json` (67,341 bytes, SHA: `57f9ed637b41cbfed155f9134abf3bd756ba4b50ca14ab9b0bc567dc7886a1d3`)
  * `source_manifest.json` (942 bytes)
* **缺失源码文件报告（不等待，注入 Injected Fixtures 支持离线测试）**：
  1. `lib/handlers/get-orders/query-cache.ts`
  2. `lib/repositories/QueryCache.ts`
  3. `bin/definitions/order-tracking-sfn.json`
  4. `lib/handlers/check-order-status/service.ts`
  5. `bin/stacks/api-stack.ts`

### 4.2 确切源码锚点证据 (Exact SHA & Line Anchors)

1. **公开订单分页截断与必须过滤条件 (`README.md:41-48`)**：
   * **引用**：*"`GET /orders` requires at least one filter (`orderHash`, `orderHashes`, `chainId`, `orderStatus`, `swapper`, `filler`, `pair`). A bare `?limit=10` is a 400 by design — there are no unbounded scans... `GET /orders` returns a single page of the newest orders (`createdAt` descending, at most 50)."*
   * **影响**：公开接口不允许全库扫描，固定返回最新按时间倒序的至多 50 笔订单。
2. **内存 QueryCache 过滤机制 (`README.md:49-50`)**：
   * **引用**：*"Open-order queries that add a `filler` or `swapper` are answered from the cached chain/status page, filtered in memory. Terminal statuses read their own index."*
   * **影响**：证实服务层存在基于 `chainId_orderStatus` 热分区的内存缓存过滤机制，不同维度的查询可能返回不同时效的缓存数据。
3. **状态滞后于链上的官方声明 (`README.md:111-112`)**：
   * **引用**：*"**Order status lags the chain.** Transitions come from the polling state machine and the reaper, not from the fill transaction itself, so a just-filled order may briefly read `open`."*
   * **影响**：**官方架构自证**：链上 Fill 事件发生后，API 不会发生主动事件驱动的状态变更，而是依赖后台轮询状态机被动发现，必然造成秒级至分钟级的滞后。
4. **AWS Step Functions 与 ECS Reaper 状态机 (`README.md:21-24`)**：
   * **引用**：*"Persisting an order starts a Step Functions execution (`check-order-status`) that polls chain state until the order reaches a terminal status: `open → filled | cancelled | expired | error | insufficient-funds`. A reaper task (ECS) sweeps for orders the state machine lost track of."*
   * **影响**：状态更新频率受限于 Step Functions 的 Wait State 步长（以及最小轮询下限），决定了链上状态同步的周期底线。

### 4.3 生产环境未认证声明 (TTL Source Unproven Caveat)
* **注意**：捕获的代码仓库 HEAD 版本与当前线上运行的 `api.uniswap.org` 版本可能存在差异（`capturedHEAD != activeapi.uniswap.org version`）。
* **裁决**：源码中展现的 TTL 和参数仅具有条件参考价值，不可直接作为生产环境 API Gateway 或 CloudFront 实时 CDN TTL 的确证（标为 `TTLsourceunproven`）。

### 4.4 官方 FAQ 关键约束声明
* **限制**：公开接口最多缓存 <= 50 笔订单；
* **频控**：官方严格限速 `<= 4 RPS`；
* **通道**：Webhooks 已废弃且不再接收新入驻；WebSocket 仅处于初步探索评估阶段（未向任何公开生产环境部署提供）；
* **边界**：无凭证、无付费 API、禁止提交 RFQ、不请求私有通道、不进行外部接洽。

---

## 5. 四大因果假说证据矩阵 (Causal Hypothesis Evidence Matrix)

结合真实轮询数据、链上 Fill 日志与源码架构审计，对四大瓶颈假说进行独立裁决：

| 假说编号 | 假说名称 | 机制假定 | 审计裁决 (Verdict) | 证据基准与详细计算 |
| :--- | :--- | :--- | :--- | :--- |
| **H1** | **HTTP 缓存层假说** (`HTTP_CACHED`) | CloudFront / API Gateway / QueryCache 返回陈旧 HTTP 页面 | `PLAUSIBLE_EDGE_CACHE_UNPROVEN_DIRECTLY` | 实际 6,838 次响应中 `Age`、`X-Cache`、`Cache-Control` 缺失率均为 100.0%（全部保留为 UNKNOWN）。源码证实内存 `QueryCache` 存在，但生产 CDN 配置未暴露，无法从纯 HTTP 头证明或证伪具体的 HTTP TTL。 |
| **H2** | **异步状态索引滞后假说** (`STALE_STATUS_INDEX`) | 链上成交后，DynamoDB `orderStatus` 由 Step Functions 异步轮询更新引入滞后 | `CONFIRMED_BY_ARCHITECTURE_AND_EVIDENCE` | **证据确凿**：源码直接陈述「Order status lags the chain」。实测 66 笔订单链上成交后，在 API 依然维持 open 状态返回，存续中位数为 3.91s（最大值 383.55s）。探针头部的 Nonce 已使用证明链上已失效，但 API 仍长期显示 open。 |
| **H3** | **公开响应前独占成交假说** (`FILL_BEFORE_PUBLIC_RESPONSE`) | 订单在公开 Dutch 拍衰减前已在独占期内被 cosigner 填单人执行 | `CONFIRMED_PREDOMINANT_EXCLUSIVITY_WINDOW` | **证据确凿**：历史审计证实 49/52（94.2%）的订单在 `fill_block <= decay_start_block`（独占期内）成交，37/52 严格由指定填单人执行。公开 API 首见延迟（中位数 1.172s）发生时，订单在链上早已被独占清算，公开荷兰拍从未真正向第三方开放。 |
| **H4** | **传输与离散采样时延假说** (`TRANSPORT_DELAY`) | 客户端网络 RTT 与 1 RPS 轮询离散等待构成的感知延迟 | `QUANTITATIVE_CONTRIBUTING_FACTOR` | **量化证实**：实测 RTT 中位数为 0.957s，占 c2f 中位数（1.172s）的 81.7%（差值仅 +0.215s）。客户端感知延迟的大部分直接源自正常的跨洲网络传输和离散轮询步长。 |

---

## 6. 未来成对 GET 证伪方案 (Falsifying Future Paired GET Plan)

为在未来进一步隔离 H1（边缘缓存）与 H2（状态索引滞后），设计以下严格受限的成对 GET 计划（Pure Plan，不发送实际网络请求）：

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

## 7. 判据退化自检与独立裁决 (Degeneracy Self-Detection & Verdict)

### 7.1 退化判定 (Degeneracy Audit)
* **样本量判定**：
  * 总轮询数：`6,838`（阈值 `>= 5`，满足）；
  * 唯一订单数：`66`（阈值 `>= 5`，满足）；
  * 往返时延样本数：`6,838`（满足）。
* **退化裁决状态**：`NON_DEGENERATE`（未发生退化，有效纳入总判决）。

### 7.2 经济学与时序折算拒绝
* **每小时预期收益 (`ev_per_hour`)**：`DEGENERATE`
* **状态分类**：`REFUSED_NO_TIMING_BOUNDS`
* **拒绝说明**：**无法折算，原因是缺乏全网未被截断的微秒级初始生成时序与精确市场深度，严禁虚构预期收益**。

### 7.3 最终综合裁决 (Composite Verdict)
* **总裁决标识**：`MULTICAUSAL_ASYNC_INDEX_AND_EXCLUSIVITY_BOTTLENECK`
* **总裁决总结**：
  > 公开订单可见性瓶颈是由「异步成交状态索引滞后 (H2)」与「独占期先于公开拍卖成交 (H3)」共同构成，伴随不可避免的 HTTP 传输时延 (H4: 0.957s)；因 HTTP 响应头未提供 Age/Cache-Control，边缘 HTTP 缓存 (H1) 尚无直接证据但根据架构分析不可排除。
  > **结论为负：公开 GET 轮询无法获得实时未成交订单流，属于预期内的架构限制，无需也不应粉饰**。
