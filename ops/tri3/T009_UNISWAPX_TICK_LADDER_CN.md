# T009 UniswapX 多初始化 Tick 阶梯（Tick Ladder）离线报价与 RPC 方案评估报告

## 1. 核心架构与第一性原理

本评估针对 UniswapX 在 Uniswap V3 多初始化 Tick（Multi-Tick）几何空间中的离线 Exact-Input 报价能力，建立严格源条件（strict source conditional）确定性整型模拟与分阶段只读 RPC 采集规范。

### 1.1 数学端口复用与 SHA256 审计基准
严格复用既有已审计的定点整数数学实现，拒绝重新引入潜在精度缺陷：
- `tools/shadow/amm_math/swapmath.py`：
  - SHA256: `96711dd90e227ebb44fdcaa6d460ce6b59a74214a75b4d1c5706f476cc2aa4fa`
  - 核心接口：`compute_swap_step`、`get_amount0_delta`、`get_amount1_delta`
- `tools/shadow/amm_math/tickmath.py`：
  - SHA256: `7d53e45f8fc5b1626a531c01cacb308318431bf62eae5f668cae21683df4ba11`
  - 核心接口：`get_sqrt_ratio_at_tick`、`get_tick_at_sqrt_ratio`

### 1.2 Multi-Tick 跨步几何学与覆盖性定理
在 Uniswap V3 中，单个 Tick 步进边界（Spacing Boundary）若未经 TickBitmap 明确指示，不得假定为已初始化的流动性突变点（“First spacing bound is not initializedboundary unless bitmap confirms it”）。

跨 Tick 推进规则：
1. **压缩 Tick 与向下取整（Floor）**：
   - $compressed = \lfloor tick / tickSpacing \rfloor$（对于负数必须使用向下取整，严禁直接截断除法）。
   - $wordPos = compressed \gg 8$（算术右移，符号扩展）。
   - $bitPos = compressed \pmod{256} = compressed \ \& \ 255$。
2. **流动性符号变化规则（LiquidityNet Signs）**：
   - `zeroForOne = True`（价格向下）：穿过 Tick 时，流动性扣减：$L_{new} = L - liquidityNet$。
   - `zeroForOne = False`（价格向上）：穿过 Tick 时，流动性增加：$L_{new} = L + liquidityNet$。
3. **覆盖性完备定理（Coverage Completeness）**：
   - 若模拟计算过程中，由于输入量未完全耗尽而需要搜索下一个 Word 或访问未注入的 `ticks(int24)`，状态严格置为 `UNKNOWN_PARTIAL`，保留当前已消耗的输入与已产出输出，严禁伪造剩余量为 0（`remaining == 0`）。

### 1.3 严格 EVM ABI 校验与协议变种区分
1. **slot0 解码**：
   - 规范 7-word V3（224 字节）：包含 `unlocked` 布尔字段，前 31 字节必须严格全为 0x00，末字节为 0 或 1（严格布尔 Padding 校验）。
   - 6-word 协议变种（192 字节，如 `0x3986840e...`）：识别为 `SIX_WORD_ALTERNATIVE`，其 `unlocked` 状态标记为 `UNKNOWN`，不授予规范 V3 认证。
2. **ticks 解码**：
   - 规范 8-word 结构（256 字节）：若 TickBitmap 标明初始状态为 True，但读取到的 `liquidityGross == 0`，判定为 `INVALID_PHANTOM_TICK` 异常。
3. **参数有效性**：
   - $fee \ge 1{,}000{,}000$ 判定为 `INVALID_FEE_PMAX`；
   - $token0 = token1$ 判定为 `IDENTICAL_TOKENS_ALIAS`。

---

## 2. 纯静态分阶段 RPC 计划规范（Pure Staged RPC Plans）

纯静态分阶段 RPC 计划遵循只读原则（FOREGROUND ONLY，纯 eth_call，无签名、无交易发送、无私钥）。所有请求必须严格锁定于同一区块哈希（EIP-1898 SAMEhash）。

### 2.1 阶段设计
- **Phase 1: Baseline Getters**
  - 请求：`slot0()` (0x3850c7bd), `liquidity()` (0x1a686502), `fee()` (0xddca3f43), `tickSpacing()` (0xd0c93a7c), `token0()` (0x0dfe1681), `token1()` (0xd21220a7)。
- **Phase 2: Bitmap 3 Words**
  - 根据 Phase 1 返回的 $tick$ 与 $tickSpacing$，计算中心词 $center\_word = \lfloor tick / tickSpacing \rfloor \gg 8$。
  - 请求周围 3 个词：$center\_word - 1, center\_word, center\_word + 1$（选择器 `0x5339c296`，参数 32 字节符号扩展）。
- **Phase 3: Closest Initialized Ticks (up/down 各最多 3 个)**
  - 根据 Phase 2 解码出的置 1 位，在当前 Tick 下方（$\le tick$）选择最近的最多 3 个 Tick，在当前 Tick 上方（$> tick$）选择最近的最多 3 个 Tick。
  - 生成 `ticks(int24)` 请求（选择器 `0xf30dba93`，参数 32 字节符号扩展）。

---

## 3. 真实快照（primary_fresh_tick_snapshot.json）回测与评价结果

基于 Primary 采集的真实快照数据及元数据，针对两个真实清算订单进行确定性模拟与数值校验。

### 3.1 订单 1：0xff8746167a64b67f0fba5069858f2ef1daa9d788dfe7c8b98ff19135926b187c
- **输入**：`1885000000`（代币 `0x5fc5360d0400a0fd4f2af552add042d716f1d168`）
- **输出要求**：最小 `2207016`（代币 `0xcec185eb182c47d1ba1efc84e6959e18cd620be4`）
- **候选池评估明细**：
  1. **池 0x2bda432a0bccbfb38522824986772edc3a569c35** (fee=3000, spacing=60, 规范V3):
     - 运行状态：`COMPLETED`，多 Tick 步数：4，跨越 Tick 列表：`[-67200, -67560, -67620]`
     - 消耗输入：`1885000000 / 1885000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`2215107`，要求最小：`2207016`，差值：`+8091`（证明：`2215107 - 2207016 == 8091`）
     - 数值裁决：`SUFFICIENT`（实际产出 / 要求 = 1.003666，差值比例 = +36.66 bps）
  2. **池 0x9664d869540e9d0a76f12c6623946c6d5d201e09** (fee=500, spacing=10, 规范V3):
     - 运行状态：`COMPLETED`，多 Tick 步数：4，跨越 Tick 列表：`[-67170, -67180, -67190]`
     - 消耗输入：`1885000000 / 1885000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`2277984`，要求最小：`2207016`，差值：`+70968`（证明：`2277984 - 2207016 == 70968`）
     - 数值裁决：`SUFFICIENT`（实际产出 / 要求 = 1.032156，差值比例 = +321.56 bps）
  3. **池 0x74ae6c0844424de30f0bb7268c0976cc2e45eec3** (fee=500, spacing=10, 规范V3):
     - 运行状态：`ZERO_LIQUIDITY_BLOCKED`（当前流动性为 0）
     - 消耗输入：`0 / 1885000000`，剩余量：`1885000000`
     - 实际产出：`0`，差值无法折算
     - 数值裁决：`ZERO_LIQUIDITY_BLOCKED`
  4. **池 0x78b4382721830f573916858c3ff10f6072d09897** (fee=500, spacing=10, 规范V3):
     - 运行状态：`COMPLETED`，多 Tick 步数：1，未跨越 Tick（当前区间流动性充足）
     - 消耗输入：`1885000000 / 1885000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`2276666`，要求最小：`2207016`，差值：`+69650`（证明：`2276666 - 2207016 == 69650`）
     - 数值裁决：`SUFFICIENT`（实际产出 / 要求 = 1.031558，差值比例 = +315.58 bps）

### 3.2 订单 2：0xe01eac6b3d5d4bd30727acc47f7ded36881ed40318e07735c2545a4313a28906
- **输入**：`750000000`（代币 `0x5fc5360d0400a0fd4f2af552add042d716f1d168`）
- **输出要求**：最小 `5905363984004359918325`（代币 `0x020bfc650a365f8bb26819deaabf3e21291018b4`）
- **候选池评估明细**：
  1. **池 0x4b0c312ffbb068f6a0bea128759e35d94b94d0e1** (fee=10000, spacing=200, 规范V3):
     - 运行状态：`COMPLETED`，多 Tick 步数：1，未跨越 Tick
     - 消耗输入：`750000000 / 750000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`6014109855870160023711`，要求最小：`5905363984004359918325`，差值：`+108745871865800105386`（证明：`6014109855870160023711 - 5905363984004359918325 == 108745871865800105386`）
     - 数值裁决：`SUFFICIENT`（实际产出 / 要求 = 1.018415，差值比例 = +184.15 bps）
  2. **池 0x3986840e83e64c113b4ebeeed6b3223528e06ed9** (fee=2500, spacing=60, 变种协议 SIX_WORD_ALTERNATIVE):
     - 运行状态：`UNKNOWN_PARTIAL`
     - 未能全部消耗原因：`BITMAP_WORD_COVERAGE_MISSING: word=-20 for tick=-297336`（快照中缺少该变种池的 tickBitmap 数据）
     - 消耗输入：`0 / 750000000`，剩余量：`750000000`（严格保留，不伪造剩余为0）
     - 实际产出：`0`
     - 数值裁决：`UNKNOWN_PARTIAL`
  3. **池 0x43781f7ae77d99df3a52095c0b7d162828467a6e** (fee=2000, spacing=40, 规范V3):
     - 运行状态：`COMPLETED`，多 Tick 步数：4，跨越 Tick 列表：`[-297200, -297040]`
     - 消耗输入：`750000000 / 750000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`5946207457514263062315`，要求最小：`5905363984004359918325`，差值：`+40843473509903143990`（证明：`5946207457514263062315 - 5905363984004359918325 == 40843473509903143990`）
     - 数值裁决：`SUFFICIENT`（实际产出 / 要求 = 1.006916，差值比例 = +69.16 bps）

---

## 4. 判据退化（Degenerate）分析

根据核心规则第 3 条要求，若出现分母接近 0 或目标要求值非正数，必须显式标识 `DEGENERATE` 并排除出总判：
- **测试退化用例验证**：在单元测试中注入 $min\_required\_amount = 0$ 时，评估器正确识别并输出 `DEGENERATE`（原因：`REQUIRED_AMOUNT_LE_ZERO: req_amt=0`），成功将其排除出总判决。
- **当前实测数据**：在当前两个目标订单的 7 个候选池计算中，所有目标需求均满足 $min\_required\_amount > 0$ 且 $amount\_in > 0$，无退化除法发生。

---

## 5. 交付产物与 SHA256 清单

| 文件路径 | 状态 | SHA256 |
| :--- | :--- | :--- |
| `tools/chain_census/t009_uniswapx_tick_ladder.py` | 新增 | `1c253b69e260b0b51ece9331b9f79e0bd64fd92690a1259d53d0b576fb58adda` |
| `tools/chain_census/t009_uniswapx_tick_ladder_rpc_plan.py` | 新增 | `782dc61ea887088bb107d1d483e9ec81e0c180f2ef0df166f667f15ca2f7a944` |
| `tests/test_t009_uniswapx_tick_ladder.py` | 新增 | `6bab3c5c75fa778f9253e13745c310a3e0ebc52978884bfa875a35722341ddd1` |
| `OUT_DIR/t009_uniswapx_tick_ladder_evaluation.json` | 生成落盘 | `c031062c21c3051c4ecbb9385c0904962d5c5179172b425a7c8937fcee01b3dc` |
| `OUT_DIR/t009_uniswapx_tick_ladder_staged_rpc_plans.json` | 生成落盘 | `54ceda3aae43920315c20f3e9c9da74ef1a06cd27d1e3415ac357233d68184f4` |
