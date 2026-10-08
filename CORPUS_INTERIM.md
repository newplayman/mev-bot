# W-3LEG 逐块状态输入与语料库中间说明 (CORPUS_INTERIM.md)

**发布时刻**：2026-10-08 15:06Z  
**执行角色**：B-Replay (宽线 W-3LEG 离线证据/发现率回放 @ `wt-feed-w3leg-b`, commit `39f4ec21`)  
**接收对象**：C-Engine (三腿闭包引擎), Root / 主脑, A-Design (三腿系统架构)  
**输出目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T010W-logs/b-replay/`  

---

## 1. 核心边界与第一性原理声明

1. **成交事件与报价状态分离**：
   - 当前已确认的对手交易历史（Receipt / Swap Logs）只记录链上实际已发生的结果（成交块号、tx_hash、3池3币、毛利与净利）。
   - **不能拿只有成交 receipt 的 corpus 冒充完整历史报价态**。成交事件不等于评估时刻（`qb` 封块或 `qb+1` 首笔）池内可得的流动性状态（tick map, sqrtPriceX96, liquidity, reserves）。
2. **离线与实盘输入因果性严禁篡改**：
   - 无法证明先后顺序的状态输入标记为 `UNKNOWN`；严禁使用未来态（Lookahead bias）或合成储备（Synthetic reserves）人工填补。
   - 结论为负是可接受、甚至预期的结果，绝不粉饰。
3. **退化与有效分母分离**：
   - 若某子集分母 $n=0$ 或 $n$ 极小，显式标记为 `DEGENERATE`，不混入全局判据。

---

## 2. 现存语料库输入清单与 SHA 绑定

截至当前时间（2026-10-08 15:06Z），Mac 本地离线外置盘现存的逐块状态与交易数据输入清单如下：

| 数据集标识 | 路径 | 文件大小 (Bytes) | SHA256 哈希 | 覆盖段 / 时间窗 | 逐块状态覆盖类型 |
|---|---|---|---|---|---|
| **P3 终版普查报告** | `ops/census/P3_REPORT_24H_CN.md` | 18,077 | `f296288e71548d99f16c12fb1cfa6a8932714aadbf299980fd0211aa55572ae5` | seg1–seg6 (22.643h, 81514.9s) | 宏观统计报告 (无逐块原始 state) |
| **T010 中间结论** | `ops/t2/census/T010_INTERIM.md` | 2,928 | `b01958ec2d06677579c74ef91ff6ae513e126156ee50faaa3f67ea46b71ddedd` | seg1–seg6 汇总分析 | 裁决与边界声明 (消费并绑定) |
| **六段全量事实表** | `ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl` | 29,271,343 | `52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5` | seg1–seg6 (块 81709409..82509728) | 对手已确认交易 (14,458 笔，含 6,640 笔 3 腿)，含静态 `pool_details`，**无逐块动态 state** |
| **五段事实表 (旧)** | `ops/t2/census/T005_basis.jsonl` | 26,217,406 | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | seg1–seg5 (5段) | 对手已确认交易 (12,403 笔，含 5,892 笔 3 腿)，**禁止与 6 段混淆分母** |
| **T007 历史末态** | `ops/t2/census/T007_endstates.jsonl` | 7,505,523 | `12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5` | seg1–seg5 | **仅限两腿 (2-leg V3)**，共 3,117 笔状态记录；与三腿交集数 = 0 |
| **单点标准三池状态** | `ops/t2/census/T010_primary_current_tri_standard_state_actual.json` | 189,164 | `a6781c0b30d27fc7a5f5ffd877f996be4c5d8cc55b49daa5cd5aed2acc5e2980` | 单块 `83357308` (点态) | 仅单块 3 池 slot0/ticks 截面 (RPC 24 请求)，非 P3 历史窗口连续状态 |
| **P4 闭包评估报告** | `ops/t2/p4/REPORT-T023c.md` | 24,246 | `acc66c42a2d25acd33bf6b3377e94ebe8dbe551da6ab2221630b6537fad59b70` | 600s 真实窗口验证 | 明确指出：真实窗缺完整同窗 canonical/state，两腿热订单一致 |
| **P4 封块影子报告** | `ops/t2/p4/REPORT-T018.md` | 6,520 | `6c44c03ced3b2730d3ed776d3e6fc06cc6161fe47778f9095610a05c6e28e0c3` | 65min 影子窗口 | 明确指出：真实 producer/immutable 输入及完整 applied sequence 不可证 |

---

## 3. 逐块状态输入覆盖率定量诊断 (State Availability)

### 3.1 分母严格四层区分 (Corrected 4-Tier Denominators)
- **全体 3-swap 总体（$D_{all\_3swap}$，6段）**：6,640 笔。
  - 其中已知净额（$N_{known}$）：6,610 笔（合计净额 $1,584.8683 USD，平均 $69.9937 USD/h）。
  - 未定价 / 净额未知（$N_{unknown}$）：30 笔。
- **有效 3 币 3 池严格闭环（$D_{closed}$，6段）**：6,411 笔（占 3-swap 总体的 96.5512%）。
  - 排除未闭环交易：229 笔（占 3.4488%），原因全部为对手交易触及的新池在离线事实表中缺失静态元数据（token0/token1/fee 等，记录为 `MISSING_POOL_DETAILS`），无法在离线环境下证明闭环；逐单在 CSV 中保留原证据。
- **工程白名单可支持子集（$D_{whitelist}$，6段）**：4,308 笔（占有效闭环的 67.1970%）。
  - 真实图候选发现：在 1,359 个白名单池的大图上以因果 touched 输入进行 3 步闭包搜索，在 budget=64 下真实候选发现率为 48.7233% (2099/4308)，预算耗尽截断率 100.0% (4308/4308)。
- **Factory 精确报价支持子集（$D_{factory}$，6段）**：
  - 标准 Uniswap V3 工厂纯子集：155 笔（已知净额 155 笔，净额 $10.8617 USD，与 T010_INTERIM 完全一致）。
  - 标准 Uniswap Clean (V3 + V4 Clean 无 Hook) 子集：1,756 笔。
- **五段 3-swap 对照分母（$D_{5seg}$，旧 T005 口径）**：5,892 笔。
  - 差值：$6,640 - 5,892 = 748$ 笔（恰为 seg6 的 3 腿笔数，严禁混同）。

### 3.2 动态报价状态（Tick/Reserves）在各分母上的可证明因果覆盖
1. **$D_{all\_6seg}$（6,640 笔）在 `T007_endstates.jsonl` 中的覆盖**：
   - 匹配成功笔数：0 笔（0.00%）。
   - 状态缺口原因：T-007 历史提取工具显式过滤了 `swap_count == 2`，未提取三腿交易涉及池的 `before_tx`、`end_prev_block`、`end_arb_block`。
2. **在 `T010_primary_current_tri_standard_state_actual.json` 中的覆盖**：
   - 匹配成功笔数：0 笔（0.00%）。
   - 原因：该状态采集于新近区块 `83357308`，与 P3 历史窗口区块（`81709409..82509728`）块号差值达 `825780` 块，完全处于历史窗外。
3. **因果状态可用性子分母（$D_{causal\_state}$）**：
   - 当前在 Mac 离线环境：**$D_{causal\_state} = 0$**。
   - 判据诊断：**DEGENERATE（分母为 0）**。
   - 影响：在当前离线语料下，无法对历史 6,640 笔三腿交易进行逐块精准重放报价；任何宣称具有 100% 或 0% 历史精确报价发现率的结论均属伪报。

---

## 4. 交付给 C-Engine / Root 的技术结论与下一步接口建议

1. **已提取三腿事实表**：
   - B-Replay 已从 `basis_final_six_segments.jsonl` 抽取出 6,640 笔三腿环路的去重与拓扑归一化事实表（详见 `RESULT.json` 与 `corpus-manifest.json`）。
   - 包含了每笔交易的 `segment`、`block_number`、`tx_hash`、3个Leg（池地址、方向、手续费、代币三元组）、白名单状态。
2. **静态白名单与拓扑可支持子分母（$D_{whitelist}$）**：
   - 3个池全部在工程白名单/已解析元数据内的三腿交易为可用拓扑候选，C-Engine 的闭包生成器可直接以这批三元组作为真实历史拓扑的输入基准。
3. **工程下一最小动作**：
   - **对于 C-Engine**：保持三腿精确报价器（`ThreeLegRoute` / `quote_one_leg`）的严格 fail-closed 语义；在无动态 tick/reserve 输入时，明确输出 `STATE_UNAVAILABLE`，禁止使用合成价格。
   - **对于 节点影子**：未来若要衡量真实实盘发现率，必须在节点上录制带有实际 `qb` 封块状态或通过实时 newHeads 采集三池 slot0/reserves，避免历史离线 state 缺失带来的因果断层。
