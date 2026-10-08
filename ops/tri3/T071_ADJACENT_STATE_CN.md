# T071 三相邻固定哈希多字段状态度量规格与实施说明 (T071 Adjacent State Probe)

## 1. 概述与背景

本模块实现针对链上状态的**三相邻固定哈希多字段状态度量**（Three Adjacent Fixed-Hash Multi-Field State Measurement），与单块（Single-N）T010 一致性测量明确区分，并吸取历史 T003/T037 资产身份失败的教训。

- **核心目标**：在连续 3 个相邻区块高度 $[N, N+1, N+2]$ 上，严格以区块哈希（EIP-1898 `requireCanonical: True`）作为不可伪造的锚点，单批次读取 36 项核心状态，并严格验证区块间的父哈希邻接链条（Parent-Hash Adjacency Chain）与跨块跨池多字段自洽性。
- **角色定位**：Worker 严禁发起外部网络/RPC/SSH，仅提供采集探针代码、测试与规格；Primary 在正式运行时负责实际采集与验证。在实际输入尚未就绪时，探针严格运行于注入的夹具环境，缺失输入如实报告，不假装真实链上证明。

---

## 2. 架构设计与状态流程

```mermaid
flowchart TD
    A["读取当前头部 H (eth_blockNumber)"] --> B["确定基准锚点 N = H - 2，目标高度 [N, N+1, N+2]"]
    B --> C["获取 3 个区块头 (eth_getBlockByNumber)"]
    C --> D{"验证父哈希邻接链条<br/>N+1.parentHash == N.hash<br/>N+2.parentHash == N+1.hash"}
    D -- 否 --> FAIL1["判定: UNVERIFIED_ADJACENCY_MISMATCH"]
    D -- 是 --> E["构造 ONE Batch 36 eth_call<br/>6 字段 x 2 池 x 3 哈希 (EIP-1898 requireCanonical: true)"]
    E --> F["门禁检查: 墙钟预算 <= 60s, 子调用 <= 64, 健康 <= 1s, P4 暂停检查"]
    F --> G["调度单批次 RPC (HTTP 超时 <= 8s, 无重试)"]
    G --> H["复测 3 区块头 + 最终头部 H_final"]
    H --> I{"比对复测哈希与父哈希是否发生重组"}
    I -- 否 --> FAIL2["判定: UNVERIFIED_REORG_OR_HASH_MISMATCH"]
    I -- 是 --> J["严格 ABI 静态解码 36 项字段与响应 ID 校验"]
    J --> K["跨池跨块代币对与字段自洽校验 (token0 < token1, L>0, fee>0, tickSpacing>0)"]
    K --> L["离线 Fraction 诊断计算 (点位费率积与双向边际 bps)"]
    L --> M["退化判据隔离评估 (DEGENERATE 检查)"]
    M --> N["动态装配最终结论句子 (随数据指标翻转，负向结论可接受)"]
```

---

## 3. 门禁与安全规范 (Guards & Bounds)

1. **目标地址唯一锁定**：只读驱动严格仅绑定 `http://127.0.0.1:18600`，绝不接受任何外部或其它网关。
2. **RPC 方法白名单**：仅允许 `eth_blockNumber`, `eth_getBlockByNumber`, `eth_call`。
3. **零私钥/零钱包安全**：代码中严禁私钥、助记词、签名、交易发送、`from` 字段或任意地址。
4. **硬编码已知池地址**：
   - 池 0：`0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`
   - 池 1：`0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a`
5. **强制健康检查门禁 (`--health-file`)**：
   - 检查文件年龄 $\le 1.0\text{s}$。
   - 拒绝布尔类型时间戳、非有限数值（NaN/Inf）、未来时间戳（$>0.5\text{s}$ 领先）。
   - 状态必须完全满足：`fail_closed == False` 且 `status == 'ALIGNED_HEALTHY'` 且 `healthy == True`。
   - 若瞬态异常、文件缺失或不健康，立即中止（abort UNKNOWN），绝不等待重试或绕过阈值。
6. **强制暂停门禁 (`--pause-file`)**：
   - 在**每次**上游 RPC 调度前执行检查。
   - 检测到 P4 暂停文件存在时，立即执行 `sys.exit(42)`，绝不自动清除或恢复。
7. **硬性资源预算**：
   - 墙钟总预算上限：$\le 60.0\text{s}$。
   - RPC 子调用总预算：$\le 64$ 次。
   - 单次 HTTP 传输超时：$\le 8.0\text{s}$，严禁重试。
   - 调度期间预算累计计数，不可重置（Budget No Reset）。

---

## 4. 采集细节与单批次 36 调用

单批次聚合 36 个 `eth_call`，每个子调用均附带严格的 EIP-1898 块引用：
`{"blockHash": "0x...", "requireCanonical": True}`。

调用字段顺序与 4 字节静态函数选择器：
1. `slot0()`: `0x3850c7bd` —— 解码 7 words (224 字节): `sqrtPriceX96` (uint160), `tick` (int24 补码符号扩展), `observationIndex`, `observationCardinality`, `observationCardinalityNext`, `feeProtocol`, `unlocked` (bool)。
2. `liquidity()`: `0x1a686502` —— uint128 严格大于 0。
3. `fee()`: `0xddca3f43` —— uint24 严格在 $(0, 1000000)$ 之间。
4. `tickSpacing()`: `0xd0c93a7c` —— int24 严格大于 0。
5. `token0()`: `0x0dfe1681` —— 32 字节地址，padding 合规，非零地址。
6. `token1()`: `0xd21220a7` —— 32 字节地址，padding 合规，非零地址。

### 校验规则
- **ID 严格校验**：子调用 ID 严格按序号递增，响应集校验重复 ID（duplicate IDs）、缺失 ID（missing IDs）以及 RPC 错误响应。
- **代币排序与同一性**：要求每个池内 $token0 < token1$；两个池之间的 $(token0, token1)$ 必须完全相同且有序（`pairssameordered`）。
- **无状态重写**：严禁携带 `stateOverride` 或 `blockOverrides`。
- **缺失与错误**：未成功解析的锚点保留为 `UNKNOWN`，不使用 `latest`、数值回退或伪造补齐。

---

## 5. 离线 Fraction 诊断计算 (Spot-Fee Product Diagnostic)

对于每一个完整通过自洽校验的锚点 $k \in \{N, N+1, N+2\}$，使用 Python 原生 `fractions.Fraction` 进行完全无精度损失的有理数计算：

- 池 0：点位 $S_0 = \text{sqrtPriceX96}_0$，费率 $f_0$
- 池 1：点位 $S_1 = \text{sqrtPriceX96}_1$，费率 $f_1$
- 费率修正系数：$F_0 = \frac{10^6 - f_0}{10^6}$，$F_1 = \frac{10^6 - f_1}{10^6}$

### 双向点位费率积与边际 bps 计算
1. **方向 0 -> 1**：
   $$\text{Ratio}_{0 \to 1} = \frac{S_0^2}{S_1^2} \times F_0 \times F_1$$
   $$\text{MarginBps}_{0 \to 1} = (\text{Ratio}_{0 \to 1} - 1) \times 10000$$

2. **方向 1 -> 0**：
   $$\text{Ratio}_{1 \to 0} = \frac{S_1^2}{S_0^2} \times F_0 \times F_1$$
   $$\text{MarginBps}_{1 \to 0} = (\text{Ratio}_{1 \to 0} - 1) \times 10000$$

3. **正边际点统计**：若 $\text{MarginBps}_{0 \to 1} > 0$ 或 $\text{MarginBps}_{1 \to 0} > 0$，则计入该锚点具有正边际点位。统计 3 相邻块中的正边际点总数（$0 \sim 3$）。

---

## 6. 三大纪律与判据规范执行

1. **禁止写死结论句子**：
   - 脚本中无任何静态硬编码结论。所有结论句子均由判据变量（如高度跨度、解码成功字段数差值、自洽锚点数、正边际点数、重组复测标志等）动态拼接生成。
   - 明确认定：结论为负（如重组断裂、代币倒置、EIP-1898 不支持）是完全可接受的客观结果，绝不粉饰。
2. **禁止用形容词替代计算**：
   - 所有自洽判定必须伴随确切的数值与差值（例如：`成功解码字段数=36/36（差值=0）`，`自洽锚点数=3/3（差值=0）`，`区块起止差值=head_delta`）。
   - 做不出换算的必须明确注明原因。
3. **判据退化显式隔离 (DEGENERATE)**：
   - 若出现除零风险（如 $S_0 \le 0$ 或 $S_1 \le 0$）、费率越界、请求池数量非 2、或调用批次为空等情况，显式标记 `DEGENERATE` 并单独隔离报告，绝不混入整体自洽判定中。

---

## 7. 认证边界与事实声明

> [!IMPORTANT]
> **事实边界声明**：
> 1. 相邻正边际点数仅反映离线原始现货点位价差持久性；
> 2. 由于 Uniswap V3 流动性非全范围（需跨 tick 深度图）、且跨状态税率/hook/费率假设未获链上验证，触发因果性、实际可成交量、PnL 及我方 EV 仍然为 **UNKNOWN**；
> 3. 若无实际链上输入仅依赖测试夹具，则不构成真实环境证明。
