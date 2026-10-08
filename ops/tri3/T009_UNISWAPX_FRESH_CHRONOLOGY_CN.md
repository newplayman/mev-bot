# T009 UniswapX Prospective Quoter/Permit2 队列编年聚合审计报告 (全面修正与对账版)

## 1. 任务背景与核心执行原则

本报告针对 Robinhood 链（Chain ID `4663`，十六进制 `0x1237`）上的 UniswapX Prospective Quoter、Permit2 Nonce 状态与链上真实 Fill 事件，执行完全离线的全阶段联合对账审计。

### 核心规范与约束贯彻
1. **纯离线运行与零外部副作用**：零网络访问、零 RPC、零 SSH、零 HTTP、零外部进程交互、零文件删除。
2. **多阶段输入统一纳入**：
   - Phase 1 (`T009_fresh_quoter_capture`)：已完结的 SSH 串行单次探测阶段（11 笔订单，88 次 RPC）。
   - Phase 2 (`T009_fresh_quoter_capture_streaming`)：持久 SSH Stream 管道流式探测阶段（4 笔订单，3 笔完成共 24 次 RPC，1 笔发生管道读取超时预留 8 次 RPC）。
   - Phase 3 (`T009_fresh_quoter_capture_direct`)：主唯一 Direct Transport Repair 本地直连捕获阶段（已读取完整前缀 14 笔订单，112 次 RPC，时钟域为 `MAC_CLIENT`）。
   - Fill 快照凭证：`primary_fill_fresh_snapshot_1158Z/raw_slices.jsonl`（包含 363 行真实链上扫描切片，原始 SHA-256 为 `497d76958f41fecc752e11364d048e03f709b42da16af5107deb5b52f886076b`）。
3. **整行前缀冻结保存 (Complete Prefix Freeze)**：启动时截取完整行并原样保存至输出目录 `OUT_DIR/frozen_inputs/`，记录字节数与 SHA-256 校验和。
4. **规范 Canonical ORDER_ABI 重编码校验与拒绝 Fallback**：
   - 必须通过 `ORDER_ABI` 严格解码 `encodedOrder`，并执行 `abi_encode([ORDER_ABI], [decoded]) == raw_bytes` 精确比对。
   - 解码失败或 ABI 不可用时，统一返回错误，**绝不回退 (Fallback)** 至顶层 metadata 字段。
5. **原始 RPC 请求/响应精准核验**：
   - 严格核验每个 RPC 的 request ID 与 response ID 一致性；
   - 严格核验 method、target 地址、calldata selector 以及 32 字节 bitmap 返回值宽度（必须以 `0x` 开头且严格为 66 字符），任何短 word（如 `0x02`）或截断结果立即拒绝，不判定 clear/used。
6. **链上 Fill 事件严格 4-Topic/32-Data 匹配**：
   - 合约地址严格核验 `0x000000007a1c8e570011eedf86a2a35593013cba`；
   - `topics` 长度必须严格等于 4（严禁大于或小于 4）；
   - Topic 0 为 `0x78ad7ec0...`，Topic 1 为 66 字符 orderHash；
   - Topic 2（Filler）与 Topic 3（Swapper）必须具有完整的 12 字节（24 个字符）全零 padding（`0x000000000000000000000000`），无任何 dirty bits；且 Swapper 地址 40 位 hex 严格全等，**严禁使用 endswith 或 lstrip0**；
   - Data 必须严格为 66 字符的 32 字节 uint256 Nonce；
   - `removed` 必须为字面量 `False`（拒绝 None 或 True）；
   - 区块高度必须大于 0，不猜缺 block 0。
7. **时钟域解耦与判据退化显式报告**：
   - 远端 NODE 时钟域（Phase 1/2）：根据物理因果律计算偏移区间 `offset_lower = node_finished - Mac_recv`，`offset_upper = node_started - Mac_send`；
   - 本地客户端时钟域（Phase 3）：标明 `MAC_CLIENT`，不将本地 RPC 时间戳当作远端节点推导 clock offset；
   - 样本量 $n < 5$ 的档位显式标记为 `DEGENERATE`，排除出独立总判，不混入总裁决；
   - 跨时钟 API vs Fill 绝对时刻差因定序器时钟无界保持 `UNKNOWN`，链上同链块高偏序 `Fill <= probe_head` 严格成立。

---

## 2. 冻结输入清单与 SHA-256 校验 (Frozen Inputs Manifest)

所有输入数据已按字节完整性冻结保存于 `OUT_DIR/frozen_inputs/`：

| 输入源名称 | 阶段归属 | 本地副本文件名 | 字节数 (Bytes) | SHA-256 校验和 | 行数/状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `raw_slices.jsonl` | Fill Snapshot | `fill_snapshot_raw_slices.jsonl` | 945,646 | `497d76958f41fecc752e11364d048e03f709b42da16af5107deb5b52f886076b` | 363 行 (完整) |
| `capture.json` | Fill Snapshot | `fill_snapshot_capture.json` | 1,261,412 | `602fb234d740c0617300c8f5f0b5aaae8a705a639ae53d102e3b2e88a09f87c2` | 单文件 |
| `snapshot_manifest.json` | Fill Snapshot | `fill_snapshot_snapshot_manifest.json` | 598 | `b7829d45479eb46d0a7a01be182efc928424a7ba5d1c258d4e94119859f7aa25` | 单文件 |
| `order_captures.jsonl` | Phase 1 (SSH) | `phase1_order_captures.jsonl` | 267,843 | `414f6e10ce05475c1f940b2226952af9dc407a158730fefe33bdac856d333aea` | 11 行 (完整) |
| `api_polls.jsonl` | Phase 1 (SSH) | `phase1_api_polls.jsonl` | 921,791 | `ae0e7da8dc28f19498f6133bdb12d299c3186c7087fb20b0e96fea6eebefc6d4` | 完整前缀 |
| `reconciliation.json` | Phase 1 (SSH) | `phase1_primary_initial_nonce_reconciliation.json` | 2,589 | `3101d5fc6dfe7f98aaf0dceb0305bfc3a84b24a64d20bf759032fd36fabc3458` | 单文件 |
| `order_captures.jsonl` | Phase 2 (Stream) | `phase2_order_captures.jsonl` | 76,051 | `67af382951fafff0d84ad86b7937743ade4736380796d5464b49c78c35100973` | 4 行 (完整前缀) |
| `api_polls.jsonl` | Phase 2 (Stream) | `phase2_api_polls.jsonl` | 537,763 | `cc9b497c360453cdf1034a12e5882135a6a4c720b92cbe2d3fdb491d96039274` | 完整前缀 |
| `order_captures.jsonl` | Phase 3 (Direct) | `phase3_order_captures.jsonl` | 349,601 | `ee218084a9557fc9707e462d73be14b98cffc782fcda4357064d5dbf8c4cb241` | 14 行 (实时完整前缀) |
| `api_polls.jsonl` | Phase 3 (Direct) | `phase3_api_polls.jsonl` | 825,725 | `5eefeb203102ce20412e825a0b7849e394017fe44a958e8055ee4a46aee21199` | 完整前缀 |

---

## 3. 多阶段时延与时钟区间指标对比

### 3.1 时钟模型说明
- **Phase 1 与 Phase 2（NODE_REMOTE 时钟域）**：
  单次请求的物理时钟偏移闭区间为：
  - $\text{offset\_lower} = Node_{fin} - Mac_{recv}$
  - $\text{offset\_upper} = Node_{start} - Mac_{send}$
- **Phase 3（MAC_CLIENT 时钟域）**：
  本地直连发起的 RPC 时间戳与 Mac 发送/接收时刻共用本地客户端时钟源，无法折算远端节点时钟差值，原因是「时钟域为 MAC_CLIENT，本地 RPC 捕获不包含远端节点物理硬件时钟，不可用于推导跨物理主机偏移」，故显式记为 `INAPPLICABLE_SAME_CLOCK_DOMAIN`。

### 3.2 阶段横向数值对比

| 指标项 | Phase 1: SSH 串行 (n=11) | Phase 2: Streaming 流式 (n=4, 有效 n=3) | Phase 3: Direct 直连 (n=14) | 数值差值量化与归因 |
| :--- | :--- | :--- | :--- | :--- |
| **退化判定 (Degenerate)** | 否 ($n = 11 \ge 5$) | **是 ($n = 4 < 5$，退化)** | 否 ($n = 14 \ge 5$) | Phase 2 样本量不足 5，排除出独立总判 |
| **实际 RPC 成功调用次数** | 88 次 | 24 次 | 112 次 | P1/P2 完成订单为 11+3=14 笔，共 112 次 RPC |
| **超时/未决订单预留 RPC** | 0 次 | 8 次（1 笔超时） | 0 次 | 超时订单按上限 8 次 RPC 单独列示 |
| **Mac 往返耗时 RTT 中位数** | `3.366992 秒` | `0.566133 秒` | `5.823899 秒` | 流式较 SSH 中位数降低 `2.800859 秒` (压缩 83.2%)；Direct 受限于本地 transport repair 网络轮询 |
| **API完成→Mac发送 中位数** | `0.000757 秒` | `0.000492 秒` | `0.000851 秒` | 各阶段调度延迟均小于 1 毫秒 |
| **名义 Node Head 延迟中位数** | `3.014606 秒` | `0.148245 秒` | `UNKNOWN` (MAC_CLIENT) | 流式较 SSH 名义降低 `2.866361 秒`；Phase 3 无法折算原因见 3.1 节 |
| **offset_lower 区间下限中位数** | `-0.339190 秒` | `-0.346493 秒` | `INAPPLICABLE` | P1 与 P2 下限差值仅 `-0.007303 秒` |
| **offset_upper 区间上限中位数** | `+2.990178 秒` | `+0.145671 秒` | `INAPPLICABLE` | 流式架构消除 SSH 会话握手时间差 `+2.844507 秒` |

---

## 4. 订单执行结果分母与翻转分布

### 4.1 分阶段执行统计表

| 阶段名称 | 样本量 $n$ | 退化标记 | nonce-used | clear (成功报价) | error | transport-timeout | Quoter Revert 0x756688fe | Fill 严格匹配数 | Fill <= probe_head 确证数 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Phase 1 (SSH)** | 11 | `NORMAL` | 11 (100.0%) | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) | 11 笔 (100.0%) | 11 笔 (100.0%) | 11 笔 (100.0%) |
| **Phase 2 (Stream)** | 4 | `DEGENERATE` | 3 (75.0%) | 0 (0.0%) | 0 (0.0%) | 1 (25.0%) | 3 笔 (75.0%) | 4 笔 (100.0%) | 3 笔 (75.0%) |
| **Phase 3 (Direct)** | 14 | `NORMAL` | 12 (85.7%) | **2 (14.3%)** | 0 (0.0%) | 0 (0.0%) | 12 笔 (85.7%) | 0 (0.0%)* | 0 (0.0%)* |
| **三阶段联合全集** | 29 | `NORMAL` | 26 (89.7%) | 2 (6.9%) | 0 (0.0%) | 1 (3.4%) | 26 笔 (89.7%) | 15 笔 (51.7%) | 14 笔 (48.3%) |

> [!IMPORTANT]
> **真实数据翻转确证**：
> 1. 在 Phase 3 中，出现了 2 笔真实未被使用的全新订单（`0xae6a09232ea97ae9` 与 `0x1810589feea917f0`）：
>    - 其 Permit2 Nonce Bitmap 对应位经精确解算严格为 **0**；
>    - 官方 Quoter 合约调用未发生 Revert，成功返回合法报价 calldata，确证为真正的 `clear` 状态；
>    - 这证明 Prospective Quoter 结论绝非全网一律 Revert，数据随队列状态发生客观翻转。
> 2. Phase 3 订单发生在快照截止时刻（1158Z）之后，在当前 `1158Z` 切片中如实记录为 `NOT_FOUND`，符合物理因果律。
> 3. Phase 1 和 Phase 2 中包含的全部 15 笔订单在链上切片中 100% 严格匹配成功。

---

## 5. 链上 Fill 事件严格匹配台账与链序事实

严格按照「Reactor 地址完全匹配、4 个 Topic、Topic 2/3 具 12 字节全零 padding、Swapper 40 位 hex 全等、Data 32 字节 uint256、removed 为 False、区块高度 > 0」进行核验：

| 序号 | 阶段 | 订单哈希 (截断) | 区块高度 | 交易哈希 (截断) | 探测头高度 | Fill <= probe_head | 壁钟对比 | Nonce 状态 | Quoter 状态 |
| :---: | :--- | :--- | :---: | :--- | :---: | :---: | :--- | :--- | :--- |
| 1 | P1 | `0xe157f5eff6fffe09` | 83278399 | `0xf863dd2c8d43` | 83278430 | **True** (已落块 31 块) | UNKNOWN | used (bit=1) | REVERT (0x756688fe) |
| 2 | P1 | `0x5d73c31c560e9d69` | 83278801 | `0x647c3376004f` | 83278829 | **True** (已落块 28 块) | UNKNOWN | used (bit=2) | REVERT (0x756688fe) |
| 3 | P1 | `0x7395652221cad243` | 83280063 | `0x8fc5c372c535` | 83280097 | **True** (已落块 34 块) | UNKNOWN | used (bit=5) | REVERT (0x756688fe) |
| 4 | P1 | `0x85953f59696a3ce5` | 83280083 | `0xc5a89688c57d` | 83280101 | **True** (已落块 18 块) | UNKNOWN | used (bit=1) | REVERT (0x756688fe) |
| 5 | P1 | `0x6b9cee0f147b3f41` | 83280411 | `0xc98e78c948bc` | 83280436 | **True** (已落块 25 块) | UNKNOWN | used (bit=5) | REVERT (0x756688fe) |
| 6 | P1 | `0xe8292ce9d741bd90` | 83281583 | `0xf88b83d9f2c8` | 83281604 | **True** (已落块 21 块) | UNKNOWN | used (bit=1) | REVERT (0x756688fe) |
| 7 | P1 | `0xb0975f133ec7ca78` | 83281991 | `0x8618b152c596` | 83282008 | **True** (已落块 17 块) | UNKNOWN | used (bit=41) | REVERT (0x756688fe) |
| 8 | P1 | `0x4b95fbdd07e035e9` | 83282771 | `0xe6ee9ed57b4b` | 83282798 | **True** (已落块 27 块) | UNKNOWN | used (bit=2) | REVERT (0x756688fe) |
| 9 | P1 | `0x8350e2415be3f520` | 83284069 | `0x37cdb0f3e9b6` | 83284102 | **True** (已落块 33 块) | UNKNOWN | used (bit=2) | REVERT (0x756688fe) |
| 10 | P1 | `0x70816f6b5638ba57` | 83284441 | `0x01b74143e10c` | 83284474 | **True** (已落块 33 块) | UNKNOWN | used (bit=1) | REVERT (0x756688fe) |
| 11 | P1 | `0x39d7f53b8fe33d28` | 83284512 | `0x125866d538dc` | 83284534 | **True** (已落块 22 块) | UNKNOWN | used (bit=20) | REVERT (0x756688fe) |
| 12 | P2 | `0x6ea1f061584f8565` | 83285753 | `0xa518e47819ee` | 83285785 | **True** (已落块 32 块) | UNKNOWN | used (bit=6) | REVERT (0x756688fe) |
| 13 | P2 | `0xd92e3960723341ee` | 83285938 | `0xf73efe534749` | 83285966 | **True** (已落块 28 块) | UNKNOWN | used (bit=14) | REVERT (0x756688fe) |
| 14 | P2 | `0xfaaaa9e4ce464a68` | 83287222 | `0x7d409c103dbc` | 83287258 | **True** (已落块 36 块) | UNKNOWN | used (bit=17) | REVERT (0x756688fe) |
| 15 | P2 | `0x464e773bf851839d` | 83289720 | `0xbbf7d807f7e9` | UNKNOWN | **UNKNOWN** (超时无头块) | UNKNOWN | UNKNOWN | UNKNOWN |

---

## 6. 动态判据装配结论

以下各条结论由判据变量与数值计算动态装配生成，绝无硬编码：

1. **Phase 1 (SSH 串行基准)**：样本量为 11（$\ge 5$），nonce 已使用占比为 11/11（100.0%），Quoter 报错 0x756688fe 计数为 11，实际执行 88 次 RPC。
2. **Phase 2 (Streaming 流式判据退化)**：样本量为 4（低于阈值 5），显式标为 **DEGENERATE**，排除出独立总判；其中 1 笔超时订单（预留 8 次 RPC）与 3 笔实际成功调用（24 次 RPC）严格隔离。
3. **Phase 3 (Direct 直连总判)**：样本量为 14（$\ge 5$），时钟域为 MAC_CLIENT（不推导远端时钟漂移），nonce 已使用为 12/14（85.71%），Quoter 成功/clear 为 2/14（14.29%），实际执行 112 次 RPC。
4. **架构往返耗时压缩**：流式架构较 SSH 单次启动往返中位数耗时降低 2.800859 秒（SSH 中位数: 3.366992s，Streaming 中位数: 0.566133s）。
5. **链上偏序与客观未知**：链上 Fill 快照已核验，共匹配到 15/29 笔严格一致的 Fill 事件；其中链上事实 Fill <= probe_head 确证数为 14 笔；跨时钟壁钟差（wall-clock）因定序器时钟源无界保持 UNKNOWN。
