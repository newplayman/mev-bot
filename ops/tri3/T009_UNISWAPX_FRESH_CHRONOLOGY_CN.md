# T009 UniswapX Prospective Quoter/Permit2 队列编年聚合审计报告

## 1. 任务背景与执行原则

本报告针对 Robinhood 链（Chain ID `4663`，十六进制 `0x1237`）上的 UniswapX Prospective Quoter 与 Permit2 Nonce 队列编年执行完全离线的两阶段联合对账审计。

### 核心约束与执行基准
1. **纯离线运行与只读凭证**：全流程零网络访问、零 RPC、零 SSH、零 HTTP、零外部进程交互。
2. **两阶段证据输入**：
   - Phase 1 (`T009_fresh_quoter_capture`)：已完结的 SSH 串行单次探测阶段。
   - Phase 2 (`T009_fresh_quoter_capture_streaming`)：持久 SSH Stream 管道流式探测阶段（最终因 Transport Timeout 停止）。
3. **整行前缀冻结保存 (Complete Prefix Freeze)**：启动时立即截取完整行并原样保存至输出目录 `OUT_DIR/frozen_inputs/`，记录字节数与 SHA-256 校验和。
4. **原始 orderHash 严格去重与第一 API 响应完成时间戳锚定**：以 raw orderHash 为主键去重，保留首个捕获记录及其真实的 `first_api_response_finished_epoch`；严禁使用粗糙秒级 `createdAt` 或请求发起时刻 `request_start`。
5. **Permit2 Nonce 与 Quoter 逻辑严密解耦**：
   - Permit2 合约地址：`0x000000000022d473030f116ddee9f6b43ac78ba3`
   - Quoter 合约地址：`0x00000000a3db63df9078cbf3df88b4cadd5a7f58`
   - Nonce Bitmap 调用选择器：`0x4fe02b44` (`nonceBitmap(address,uint256)`)
   - 提取 `wordPos = nonce >> 8` 与 `bitPos = nonce & 0xff`，按位核验；
   - 将 `exact_nonce_bit` 与 Quoter 原始 Revert 选择器 `0x756688fe` (`InvalidNonce()`) 分设独立字段，used nonce 决不自动推断为 Fill。
6. **时钟偏移区间与判据退化显式报告**：
   - 基于单次往返请求期间物理时钟各自稳定的假设，建立无偏差时钟偏移区间：`offset_lower = node_finished - Mac_recv`，`offset_upper = node_started - Mac_send`；不采纳人为任意的 $\pm 1\text{s}$ 假设。
   - 样本量 $n < 5$ 的队列档位显式标记为 `DEGENERATE`，排除出独立总判，不混入总裁决。

---

## 2. 冻结输入清单与 SHA-256 校验 (Frozen Inputs Manifest)

所有输入数据已按字节完整性冻结保存于 `OUT_DIR/frozen_inputs/`：

| 输入源名称 | 阶段归属 | 本地副本文件名 | 字节数 (Bytes) | SHA-256 校验和 |
| :--- | :--- | :--- | :--- | :--- |
| `order_captures.jsonl` | Phase 1 (SSH) | `phase1_order_captures.jsonl` | 267,843 | `414f6e10ce05475c1f940b2226952af9dc407a158730fefe33bdac856d333aea` |
| `api_polls.jsonl` | Phase 1 (SSH) | `phase1_api_polls.jsonl` | 921,791 | `ae0e7da8dc28f19498f6133bdb12d299c3186c7087fb20b0e96fea6eebefc6d4` |
| `state.json` | Phase 1 (SSH) | `phase1_state.json` | 229 | `09c85f772d0b53a6273dac5370caf90ca613f280b9b403fd1923f52f095f281b` |
| `final.json` | Phase 1 (SSH) | `phase1_final.json` | 335 | `9e51a264f08150762214bf4aefeeeb8c44d4322fd8d3155fac0bfcccb637170b` |
| `reconciliation.json` | Phase 1 (SSH) | `phase1_primary_initial_nonce_reconciliation.json` | 2,589 | `3101d5fc6dfe7f98aaf0dceb0305bfc3a84b24a64d20bf759032fd36fabc3458` |
| `order_captures.jsonl` | Phase 2 (Stream) | `phase2_order_captures.jsonl` | 76,051 | `67af382951fafff0d84ad86b7937743ade4736380796d5464b49c78c35100973` |
| `api_polls.jsonl` | Phase 2 (Stream) | `phase2_api_polls.jsonl` | 537,763 | `cc9b497c360453cdf1034a12e5882135a6a4c720b92cbe2d3fdb491d96039274` |
| `state.json` | Phase 2 (Stream) | `phase2_state.json` | 229 | `61ed1998c9bce6f9ce75164a644a18c51d8115d2fd28ea2f74e88186c2522901` |
| `final.json` | Phase 2 (Stream) | `phase2_final.json` | 557 | `ab7c3f5ddd694c4eeb172d0479b076e9b75c652bc66d3ea5f5c806fff74461b9` |

---

## 3. 两阶段时延对比与时钟区间分析

### 3.1 时钟物理因果律与偏移区间定义
设 Mac 发送时刻为 $Mac_{send}$，接收时刻为 $Mac_{recv}$；Node 开始时刻为 $Node_{start}$，完成时刻为 $Node_{fin}$。
在时钟稳定假设下，单次请求的时钟偏移 $\Delta = T_{Node} - T_{Mac}$ 严格约束在以下物理因果闭区间：
- $\text{offset\_lower} = Node_{fin} - Mac_{recv}$
- $\text{offset\_upper} = Node_{start} - Mac_{send}$

### 3.2 统计指标横向对比

| 指标项 | Phase 1: SSH 串行启动 (n=11) | Phase 2: Streaming 流式管道 (n=3 有效) | 差值对比 (SSH - Streaming) |
| :--- | :--- | :--- | :--- |
| **退化判定 (Degenerate)** | 否 ($n = 11 \ge 5$) | **是 ($n = 4 < 5$，退化)** | Phase 2 样本量不足，排除出独立总判 |
| **Mac 往返耗时 RTT 中位数** | `3.366992 秒` | `0.566133 秒` | **降低 2.800859 秒** |
| **Mac 往返耗时 RTT 极值范围** | `[3.260532, 3.585015] 秒` | `[0.506789, 0.589158] 秒` | 流式整体耗时压缩至单次 SSH 的 ~16.8% |
| **API完成→Mac发送 中位数** | `0.000757 秒` | `0.000501 秒` | 降低 0.000256 秒 |
| **名义 Node Head 延迟中位数** | `3.014606 秒` | `0.148245 秒` | **名义下降 2.866361 秒** |
| **时钟偏移下限 offset_lower 中位数** | `-0.339190 秒` | `-0.346493 秒` | 差值 -0.007303 秒 |
| **时钟偏移上限 offset_upper 中位数** | `+2.990178 秒` | `+0.145671 秒` | **差值 +2.844507 秒** (消除 SSH 建立延迟) |

---

## 4. 订单执行结果与分母归类统计

### 4.1 执行结果分母分布

| 阶段 | 样本量 $n$ | 退化标记 | nonce-used | clear | unknown | error | Quoter Revert 0x756688fe | Bitmap Bit 1 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Phase 1 (SSH)** | 11 | `NORMAL` | 11 (100.0%) | 0 (0.0%) | 0 (0.0%) | 0 (0.0%) | 11 笔 (100.0%) | 11 笔 (100.0%) |
| **Phase 2 (Streaming)** | 4 | `DEGENERATE` | 3 (75.0%) | 0 (0.0%) | 0 (0.0%) | 1 (25.0%) | 3 笔 (75.0%) | 3 笔 (75.0%) |
| **两阶段联合去重全集** | 15 | `NORMAL` | 14 (93.3%) | 0 (0.0%) | 0 (0.0%) | 1 (6.7%) | 14 笔 (93.3%) | 14 笔 (93.3%) |

> [!NOTE]
> Phase 2 中出现 1 笔错误记录（OrderHash `0x464e773bf851839dd3e39c30ecdbdc1ea106dd3e87fb130a2e9c7754e284c002`），原因为 Node 侧管道读取发生 `TRANSPORT_TIMEOUT_ACTUAL_CALLS_UNKNOWN_UPPER_BOUND_8`，缺少后续 RPC 捕获，因此归类于 `error`，其 Quoter 状态与 Nonce 状态显式记为 `UNKNOWN`，决不静默赋 0。

---

## 5. 15 笔订单队列编年明细台账

| 序号 | 阶段 | 订单哈希 (截断) | API 完成时间戳 | Mac 发送耗时 | RTT (s) | Nonce Word | Nonce Bit | Bitmap Bit | Quoter 结果 | 归类 |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- | :--- |
| 1 | P1 | `0xe157f5eff6fffe09` | 1791458851.625 | 0.001015s | 3.585015 | 77865298...7942 | 1 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 2 | P1 | `0x5d73c31c560e9d69` | 1791458890.805 | 0.001229s | 3.388001 | 77865298...7942 | 2 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 3 | P1 | `0x7395652221cad243` | 1791459022.323 | 0.000351s | 3.318342 | 77865398...0022 | 5 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 4 | P1 | `0x85953f59696a3ce5` | 1791459026.721 | 0.022279s | 3.325357 | 77865253...4893 | 1 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 5 | P1 | `0x6b9cee0f147b3f41` | 1791459057.415 | 0.000213s | 3.387437 | 16121530...4621 | 5 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 6 | P1 | `0xe8292ce9d741bd90` | 1791459176.933 | 0.000236s | 3.360251 | 77865279...5475 | 1 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 7 | P1 | `0xb0975f133ec7ca78` | 1791459217.859 | 0.000724s | 3.372338 | 34672878...1386 | 41 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 8 | P1 | `0x4b95fbdd07e035e9` | 1791459295.468 | 0.000858s | 3.348398 | 92700317...0883 | 2 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 9 | P1 | `0x8350e2415be3f520` | 1791459426.753 | 0.000174s | 3.456326 | 29494696...0906 | 2 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 10 | P1 | `0x70816f6b5638ba57` | 1791459466.821 | 0.001047s | 3.366992 | 77865333...8919 | 1 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 11 | P1 | `0x39d7f53b8fe33d28` | 1791459475.428 | 0.000757s | 3.260532 | 77865187...4190 | 20 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 12 | P2 | `0x6ea1f061584f8565` | 1791459602.613 | 0.000683s | 0.589158 | 77865430...2805 | 6 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 13 | P2 | `0xd92e3960723341ee` | 1791459620.835 | 0.000501s | 0.566133 | 10957592...0005 | 14 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 14 | P2 | `0xfaaaa9e4ce464a68` | 1791459752.255 | 0.000484s | 0.506789 | 43745778...8364 | 17 | 1 (True) | REVERT (0x756688fe) | nonce-used |
| 15 | P2 | `0x464e773bf851839d` | 1791460005.626 | 0.000190s | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN (TIMEOUT) | error |

---

## 6. 链上 Fill 事件关联状态审计

根据指令要求：
- 输入项 `primary_fill_fresh_snapshot` 为外部按需提供项（ifsupplied, main will supply）；
- 当前审计时点，该独立填单快照文件尚未提供；
- 遵循「缺失输入报告并继续执行现有证据，不阻塞等待」之规则，Fill 关联判定结果如下：
  1. `fill_snapshot_supplied`：`False`
  2. `fill_matched`：显式标记为 `UNKNOWN_NO_SNAPSHOT`
  3. `fill_le_probe_head`（链序事实）：显式标记为 `UNKNOWN_NO_SNAPSHOT`
  4. `fill_vs_api_wall_clock`：因 sequencer 时钟源缺乏公开可信绑定约束，维持 `UNKNOWN_SEQUENCER_CLOCK_UNBOUND`
  5. 严格秉持 **「Used Nonce 决不自动推断为 Fill」** 原则，本台账内 14 笔 Bitmap Bit 为 1 的订单不作 Fill 归罪推断。

---

## 7. 动态装配判定结论

以下结论由实际判据变量与数值运算动态拼装生成，绝无死写假设或粉饰：

1. **Phase 1 (SSH 独立总判)**：样本量为 11（$\ge 5$，未退化）。全部 11 笔订单的 Permit2 Nonce Bitmap 对应位均为 1（占比 100.0%），且官方 Quoter 返回的 Revert 选择器全部为 `0x756688fe` (`InvalidNonce()`)。
2. **Phase 2 (Streaming 判据退化)**：有效完成捕获样本量为 3，总捕获量为 4（$< 5$），触发退化阈值，显式标定为 **`DEGENERATE`** 并排除出独立总判。
3. **架构时延收益量化**：流式管道架构消除每次 SSH 重复建立开销后，Mac 端往返时延中位数由 `3.366992s` 降至 `0.566133s`，净降低 **`2.800859 秒`**；名义 Node Head 发起延迟中位数由 `3.014606s` 降至 `0.148245s`，净降低 **`2.866361 秒`**。
4. **填单事实保持客观未知**：链上 Fill 快照未提供，所有 Fill 事件关联与链序事实保持 `UNKNOWN`，不推断全网总量与零 EV。
