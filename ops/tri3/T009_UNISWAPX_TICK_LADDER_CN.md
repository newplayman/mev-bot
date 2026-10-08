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
   - $compressed = \lfloor tick / tickSpacing \rfloor$（对于负数必须使用向下取整，严禁截断除法）。
   - $wordPos = compressed \gg 8$（算术右移，符号扩展）。
   - $bitPos = compressed \pmod{256} = compressed \ \& \ 255$。
2. **流动性符号变化规则（LiquidityNet Signs）**：
   - `zeroForOne = True`（价格向下）：穿过 Tick 时，流动性扣减：$L_{new} = L - liquidityNet$。
   - `zeroForOne = False`（价格向上）：穿过 Tick 时，流动性增加：$L_{new} = L + liquidityNet$。
3. **覆盖性完备定理（Coverage Completeness）**：
   - 若模拟计算过程中，由于输入量未完全耗尽而需要搜索下一个 Word 或访问未注入的 `ticks(int24)`，状态严格置为 `UNKNOWN_PARTIAL`，保留当前已消耗的输入与已产出输出，严禁伪造剩余量为 0（`remaining == 0`）。

### 1.3 严格 EVM ABI 校验与协议变种区分
1. **slot0 解码**：
   - 规范 7-word V3（224 字节）：包含 `unlocked` 布尔字段，前 31 字节必须严格全为 0x00，末字节为 0 或 1（严格布尔 Padding 校验）；`sqrtPriceX96` 在有效范围 $[MIN\_SQRT\_RATIO, MAX\_SQRT\_RATIO]$ 且高位无脏位；`tick` 在 $[MIN\_TICK, MAX\_TICK]$ 且符号扩展干净。
   - 6-word 协议变种（192 字节，如 `0x3986840e...`）：识别为 `SIX_WORD_ALTERNATIVE`，其 `unlocked` 状态标记为 `UNKNOWN`，不授予规范 V3 认证。
2. **ticks 严格 8-word 解码与脏位防御**：
   - 规范 8-word 结构（256 字节），全字段位宽与符号扩展验证：
     - word 0 (`liquidityGross`): uint128（高 16 字节全 0）；
     - word 1 (`liquidityNet`): int128（高 16 字节符号扩展干净，正数全 0，负数全 FF）；
     - word 2 & 3 (`feeGrowthOutside`): uint256；
     - word 4 (`tickCumulativeOutside`): int56（高 25 字节符号扩展干净）；
     - word 5 (`secondsPerLiquidityOutsideX128`): uint160（高 12 字节全 0）；
     - word 6 (`secondsOutside`): uint32（高 28 字节全 0）；
     - word 7 (`initialized`): bool（严格前 31 字节全 0，末字节 0 或 1）。
   - 若 TickBitmap 标明初始状态为 True，但读取到的 `liquidityGross == 0`，判定为 `INVALID_PHANTOM_TICK` 异常。
3. **参数有效性与 Native 别名禁止**：
   - $fee \ge 1{,}000{,}000$ 判定为 `INVALID_FEE_PMAX`；
   - $token0 = token1$ 判定为 `IDENTICAL_TOKENS_ALIAS`；
   - 原生代币地址 `0x0000000000000000000000000000000000000000` 绝不静默别名为 WETH，保持 `NATIVE_SENTINEL_DISTINCT_NO_ALIAS`。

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

## 3. 快照链状态验证与 RPC 审计

基于快照文件 `primary_fresh_tick_snapshot.json` 及其元数据进行严格核验：

### 3.1 链头与区块环境
- **Chain ID**：`4663`（0x1237），校验通过；
- **Head Number**：`83252188`（0x4f653dc）；
- **Head Timestamp**：`1791456170`（0x6ac773aa）；
- **Head BaseFee**：`20088000` wei（0x13284c0，~0.0201 gwei）；
- **Head Hash**：`0x77228109d91f1912abae734629b56ee4fc9550f4468eb2b0f9c6a346aaf5dbc0`；
- **状态条件性（Conditionality）**：快照中未包含独立的 post-header，记录为 `headerpost_absent = True`，评测结论属于源状态条件（source conditional），不宣称为全生命周期 RPC certified。

### 3.2 93 项 RPC 调用核验与错误隔离
- 全量 93 条 RPC 请求中：
  - 前 2 条为 chainId 与 blockHeader；
  - 后续 91 条均为严格 `eth_call`，全部携带同一 `head_hash` 且 `requireCanonical = True`；
  - 请求与响应 ID 严格一一对应，无重复 ID，选择器与目标地址匹配；
  - 成功解码评估 **7 个池子**（包含 6 个 7-word 标准池与 1 个 6-word 变种池）；
  - **第 93 条调用**：池 `0x8df767cbef77ee0997a400f11a8902aa1728e179` 调用 `slot0` 发生 `execution reverted`（`code: 3, message: execution reverted`），评估器准确记录为 `RPC_ERROR_ON_slot0`，作为部分错误保留，未影响前 7 个已验证池子。

---

## 4. 订单真实链上状态与反事实几何判定

### 4.1 核心裁决修正：过期订单不可宣称当前有效
- **订单 1**（`0xff8746...187c`）：截止时间 $deadline = 1791455023$；
- **订单 2**（`0xe01eac...8906`）：截止时间 $deadline = 1791455433$；
- 当前快照区块时间戳为 $1791456170$：
  - 订单 1 已过期：$1791456170 > 1791455023$（超时 1147 秒）；
  - 订单 2 已过期：$1791456170 > 1791455433$（超时 737 秒）；
- **结论**：两笔老订单在当前快照下均已过期（`runtime_fillability = EXPIRED`）。因此，AMM 几何即使产出达标，**绝不能宣称为常规 SUFFICIENT**，必须明确归类为：
  `COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED`
  （反事实几何满足要求但链上已过期，不可在当前链状态下履约）。

### 4.2 Required Amount 的精确计算与基线区分
- **原 `baseOutputs[0].min_amount` 仅为基线保底**：明确标明为 `BASELINE_ONLY_NOT_REQUIRED`，不是当前真实所需金额；
- **当前所需金额计算**：
  1. **Cosigner 覆盖**：有效起始输出由 cosigner 数据覆盖（订单 1 由 2263606 覆盖为 2268817；订单 2 由 6056783573337805044436 覆盖为 6075671912074129267650）；
  2. **Nonlinear Dutch Decay**：当前区块已达终点衰减（`FULL_DECAY_TERMINAL`），衰减输出量严格按用户偏好向上取整；
  3. **Exclusivity 覆盖比较**：
     - 独占所需（独占期已过，所有人享同等费率）：订单 1 为 `2212227`；订单 2 为 `5924252322740684141539`；
     - 非独占 +25bps inclusive 覆盖所需：订单 1 为 `2217758`；订单 2 为 `5939062953547535851893`。

---

## 5. 详细回测计算与数值结果

### 5.1 订单 1：0xff8746167a64b67f0fba5069858f2ef1daa9d788dfe7c8b98ff19135926b187c
- **输入**：`1885000000`（代币 `0x5fc5360d0400a0fd4f2af552add042d716f1d168`）
- **基线保底**：`2207016`（仅 baseline 不是 required）
- **衰减有效所需**：`2212227`
- **非独占 +25bps 覆盖所需**：`2217758`
- **候选池评估数值**：
  1. **池 0x2bda432a0bccbfb38522824986772edc3a569c35** (fee=3000, spacing=60, 规范V3):
     - 状态：`COMPLETED`，多 Tick 步数：4，跨越 Tick 列表：`[-67200, -67560, -67620]`
     - 消耗输入：`1885000000 / 1885000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`2215107`
     - 差值分析：
       - 相对衰减所需（`2212227`）：差值 = `+2880`，ratio = `1.001302`，diff_bps = `+13.02bps`；
       - 相对非独占+25bps所需（`2217758`）：差值 = `-2651`；
       - 相对基准保底（`2207016`）：差值 = `+8091`；
     - 裁决：`COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED`
  2. **池 0x9664d869540e9d0a76f12c6623946c6d5d201e09** (fee=500, spacing=10, 规范V3):
     - 状态：`COMPLETED`，多 Tick 步数：4，跨越 Tick 列表：`[-67170, -67180, -67190]`
     - 消耗输入：`1885000000 / 1885000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`2277984`
     - 差值分析：
       - 相对衰减所需（`2212227`）：差值 = `+65757`，ratio = `1.029724`，diff_bps = `+297.24bps`；
       - 相对非独占+25bps所需（`2217758`）：差值 = `+60226`；
       - 相对基准保底（`2207016`）：差值 = `+70968`；
     - 裁决：`COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED`
  3. **池 0x74ae6c0844424de30f0bb7268c0976cc2e45eec3** (fee=500, spacing=10, 规范V3):
     - 状态：`ZERO_LIQUIDITY_BLOCKED`（当前流动性为 0）
     - 消耗输入：`0 / 1885000000`，剩余量：`1885000000`
     - 实际产出：`0`，差值无法折算
     - 裁决：`ZERO_LIQUIDITY_BLOCKED`
  4. **池 0x78b4382721830f573916858c3ff10f6072d09897** (fee=500, spacing=10, 规范V3):
     - 状态：`COMPLETED`，多 Tick 步数：1，未跨越 Tick
     - 消耗输入：`1885000000 / 1885000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`2276666`
     - 差值分析：
       - 相对衰减所需（`2212227`）：差值 = `+64439`，ratio = `1.029129`，diff_bps = `+291.29bps`；
       - 相对非独占+25bps所需（`2217758`）：差值 = `+58908`；
       - 相对基准保底（`2207016`）：差值 = `+69650`；
     - 裁决：`COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED`

### 5.2 订单 2：0xe01eac6b3d5d4bd30727acc47f7ded36881ed40318e07735c2545a4313a28906
- **输入**：`750000000`（代币 `0x5fc5360d0400a0fd4f2af552add042d716f1d168`）
- **基线保底**：`5905363984004359918325`（仅 baseline 不是 required）
- **衰减有效所需**：`5924252322740684141539`
- **非独占 +25bps 覆盖所需**：`5939062953547535851893`
- **候选池评估数值**：
  1. **池 0x4b0c312ffbb068f6a0bea128759e35d94b94d0e1** (fee=10000, spacing=200, 规范V3):
     - 状态：`COMPLETED`，多 Tick 步数：1，未跨越 Tick
     - 消耗输入：`750000000 / 750000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`6014109855870160023711`
     - 差值分析：
       - 相对衰减所需（`5924252322740684141539`）：差值 = `+89857533129475882172`，ratio = `1.015168`，diff_bps = `+151.68bps`；
       - 相对非独占+25bps所需（`5939062953547535851893`）：差值 = `+75046902322624171818`；
       - 相对基准保底（`5905363984004359918325`）：差值 = `+108745871865800105386`；
     - 裁决：`COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED`
  2. **池 0x3986840e83e64c113b4ebeeed6b3223528e06ed9** (fee=2500, spacing=60, 变种协议 SIX_WORD_ALTERNATIVE):
     - 状态：`UNKNOWN_PARTIAL`
     - 未能全部消耗原因：`BITMAP_WORD_COVERAGE_MISSING: word=-20 for tick=-297336`（快照中缺少该变种池的 tickBitmap 数据）
     - 消耗输入：`0 / 750000000`，剩余量：`750000000`（严格保留，不伪造剩余为0）
     - 实际产出：`0`
     - 裁决：`UNKNOWN_PARTIAL`
  3. **池 0x43781f7ae77d99df3a52095c0b7d162828467a6e** (fee=2000, spacing=40, 规范V3):
     - 状态：`COMPLETED`，多 Tick 步数：4，跨越 Tick 列表：`[-297200, -297040]`
     - 消耗输入：`750000000 / 750000000`，剩余量：`0`（全额消耗证明成立）
     - 实际产出：`5946207457514263062315`
     - 差值分析：
       - 相对衰减所需（`5924252322740684141539`）：差值 = `+21955134773578920776`，ratio = `1.003706`，diff_bps = `+37.06bps`；
       - 相对非独占+25bps所需（`5939062953547535851893`）：差值 = `+7144503966727210422`；
       - 相对基准保底（`5905363984004359918325`）：差值 = `+40843473509903143990`；
     - 裁决：`COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED`

---

## 6. 判据退化（Degenerate）分析与无预设句规范

- **退化排查**：当 $effective\_required\_amount \le 0$ 或 $amount\_in \le 0$ 时，评估器自动识别并标记 `DEGENERATE`，并排除出总裁决。
- **实测数据验证**：所有候选池计算中，$req\_amt > 0$ 且 $amount\_in > 0$，无退化发生。
- **动态拼装**：所有评价结论均由数字判据变量动态拼接，支持数据随时翻转；所有数值均紧随差值证明（例如 `6014109855870160023711 - 5924252322740684141539 == 89857533129475882172`）。

---

## 7. 交付产物与 SHA256 清单

| 文件路径 | 状态 | SHA256 |
| :--- | :--- | :--- |
| `tools/chain_census/t009_uniswapx_tick_ladder.py` | 更新 | `8c35bace48786e0c73ea6fcc2cbd9eb0adfa66ba6c8b3cb9b3c20c5a121f39e4` |
| `tools/chain_census/t009_uniswapx_tick_ladder_rpc_plan.py` | 验证 | `782dc61ea887088bb107d1d483e9ec81e0c180f2ef0df166f667f15ca2f7a944` |
| `tests/test_t009_uniswapx_tick_ladder.py` | 扩展（33测试全部通过） | `2890decbedc5c0a932e37996330864695195c3a6a9ee9ba8fd9719f68e631656` |
| `OUT_DIR/t009_uniswapx_tick_ladder_evaluation.json` | 重新生成落盘 | `cd31a570002d287aaf680ea70b3f32e06840718f7a6447cb6b679739a276130b` |
| `OUT_DIR/t009_uniswapx_tick_ladder_staged_rpc_plans.json` | 生成落盘 | `54ceda3aae43920315c20f3e9c9da74ef1a06cd27d1e3415ac357233d68184f4` |
