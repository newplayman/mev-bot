# T060 Hook 机制证据前沿普查报告 (T060 Hook Mechanism Evidence Frontier Census)

**生成时间**：2026-10-08  
**工作区目录 (CWD)**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t060-hookfrontier`  
**产出物位置 (OUT_DIR)**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T060_hookfrontier/frontier.json`  
**执行模式**：前台单主进程 (FOREGROUND ONLY, Primary Alone)、无网络/RPC/SSH、禁止删除任何文件、纯离线对账  

---

## 1. 核心原则与证据边界规范

1. **结论拼装与可翻转性**：
   - 本报告与关联脚本严禁预先写死静态结论。所有结论均基于数据计算变量拼装，其布尔判据随底层输入数据动态翻转。
   - **事实告知**：结论为负是可接受、甚至预期的结果，绝不粉饰。权限位仅是合约地址低 14 位的哈希特征，不代表链上有实际代码部署、不代表实现了返佣/执行特性、亦不代表外部调用方可达。
2. **禁止形容词替代计算**：
   - 严禁空泛使用“一致”、“充裕”、“稳健”等定性修饰词。所有比对均附带精确数值与差值（例如：差值 = 0 即守恒成立；差值 != 0 即守恒异常）。无法换算者如实标注「无法折算，原因是 X」。
3. **退化样本严格隔离**：
   - 当样本池数量 $n < 5$ 时，判定统计效力不足，显式标记为 `DEGENERATE` 退化样本并从宏观无偏裁决中剥离，严禁混入最终裁决。
4. **范围声明 (Snapshot Scope)**：
   - 本普查基于给定的输入快照（Pairgraph 3413 池子拓扑），属于快照局部范围，**绝非全链全量数据 (NOT ALLCHAIN)**。

---

## 2. 输证据源输入与校验哈希

| 输入源类别 | 文件绝对路径 | 文件 SHA256 哈希 | 记录数 / 声明数 |
| :--- | :--- | :--- | :--- |
| **Formal Inputs (Pools)** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl` (Line 3) | `60a731a11c27353765ef7644ea5181cadbba0b7ae5fd912c2b34c1909ac816bb` | 3023 池 |
| **Focus Watchlist** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` | 1080 池 |
| **Verified Sources (Hooks.sol)** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0xa4e6f5500e88691fdcb289aa0e99067481434880/lib/v4-periphery/lib/v4-core/src/libraries/Hooks.sol` | `f6012d7f627259f8f32816ee8e10b1d6244067c602a178072732bcaa32086b17` | 14 个权限位常量 |
| **Top 10 清单 (Manifest)** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/manifest.json` | `e971cfef112f43bb2221379db9ca6937fec3ffb1db9231f24d14ce0dc3b5167f` | 10 个已核验 Hook |

---

## 3. 全局分母守恒与数据对账 (Denominator Conservation)

经严格去重与合并校验，所有分母划分差值均为 0，完全满足守恒定律：

### 3.1 池子集合划分守恒 (Pool Partition)
- **输入集合交并**：
  - Formal Inputs 独占池：2333
  - Focus Watchlist 独占池：390
  - 双源交集池：690
  - **并集总池数 (Total Union Pools)**：$2333 + 390 + 690 = 3413$
- **普通池与 Hook 池划分**：
  - 普通池 (Plain Pools, 无 Hook / 0x0)：3249
  - 挂载 Hook 池 (Hooked Pools, 非零 Hook)：164
  - **守恒校验**：$3413 - (3249 + 164) = 0$（数值差值 = 0，守恒成立）

### 3.2 费用类型划分守恒 (Fee Partition)
- 动态费用池 (Dynamic Fee, `fee & 0x800000 != 0`)：73
- 零费率池 (Zero Fee, `fee == 0`)：61
- 静态非零费率池 (Static Non-zero Fee)：30
- **守恒校验**：$164 - (73 + 61 + 30) = 0$（数值差值 = 0，守恒成立）

### 3.3 Hook 实例与池数累加守恒 (Hook Sum Conservation)
- **独立非零 Hook 地址数**：68
- **68 个 Hook 的关联池数总和**：$\sum_{i=1}^{68} \text{pool\_count}_i = 164$
- **守恒校验**：$164 - 164 = 0$（数值差值 = 0，每个 Hook 池均精确归属于唯一一个 Hook 地址，守恒成立）

### 3.4 交易对 (Pair) 划分与多 Hook 重叠 (Multi-Hook Overlapping Pairs)
- **挂载 Hook 的唯一定向交易对总数**：118 对
- **独占单个 Hook 的交易对数**：100 对
- **被多个不同 Hook 共同挂载的交易对数**：18 对
- **守恒校验**：$118 - (100 + 18) = 0$（数值差值 = 0，守恒成立）
- **典型多 Hook 重叠对举例**：
  - `(ETH_0x0, USDG_0x5fc536...)`：被 17 个不同 Hook 挂载，关联 22 个池；
  - `(WETH_0x0bd7d3..., USDG_0x5fc536...)`：被 6 个不同 Hook 挂载，关联 13 个池；
  - `(USDG_0x5fc536..., 0xd0601ce1...)`：被 5 个不同 Hook 挂载，关联 5 个池。

---

## 4. Uniswap v4 Hooks.sol 常量核验与低 14 位权限解码

通过检查本地 `T006_verified_sources` 中的 Uniswap v4 核心库 `Hooks.sol`，14 个权限位常量掩码定义如下：
- 总掩码 `ALL_HOOK_MASK` = `(1 << 14) - 1` = `0x3fff` (16383)

| 权限位名称 | 位移操作 | 十进制值 | 十六进制掩码 | 功能分类 |
| :--- | :--- | :--- | :--- | :--- |
| `BEFORE_INITIALIZE` | `1 << 13` | 8192 | `0x2000` | 初始化回调 |
| `AFTER_INITIALIZE` | `1 << 12` | 4096 | `0x1000` | 初始化回调 |
| `BEFORE_ADD_LIQUIDITY` | `1 << 11` | 2048 | `0x0800` | 流动性回调 |
| `AFTER_ADD_LIQUIDITY` | `1 << 10` | 1024 | `0x0400` | 流动性回调 |
| `BEFORE_REMOVE_LIQUIDITY` | `1 << 9` | 512 | `0x0200` | 流动性回调 |
| `AFTER_REMOVE_LIQUIDITY` | `1 << 8` | 256 | `0x0100` | 流动性回调 |
| `BEFORE_SWAP` | `1 << 7` | 128 | `0x0080` | Swap 回调 |
| `AFTER_SWAP` | `1 << 6` | 64 | `0x0040` | Swap 回调 |
| `BEFORE_DONATE` | `1 << 5` | 32 | `0x0020` | 捐赠回调 |
| `AFTER_DONATE` | `1 << 4` | 16 | `0x0010` | 捐赠回调 |
| `BEFORE_SWAP_RETURNS_DELTA` | `1 << 3` | 8 | `0x0008` | 返回 Delta (净额结算) |
| `AFTER_SWAP_RETURNS_DELTA` | `1 << 2` | 4 | `0x0004` | 返回 Delta (净额结算) |
| `AFTER_ADD_LIQUIDITY_RETURNS_DELTA`| `1 << 1` | 2 | `0x0002` | 返回 Delta (净额结算) |
| `AFTER_REMOVE_LIQUIDITY_RETURNS_DELTA`| `1 << 0` | 1 | `0x0001` | 返回 Delta (净额结算) |

### 核心区分：Delta 返回位 vs Swap 回调位
- **Swap 回调位**（`BEFORE_SWAP`, `AFTER_SWAP`）：控制池子交易前后是否调用 Hook 合约接口。
- **Delta 返回位**（`BEFORE_SWAP_RETURNS_DELTA`, `AFTER_SWAP_RETURNS_DELTA`）：指示 Hook 回调是否接管并修改资金交换净额。
- **合约约束规则**：Uniswap v4 规定，未开启对应回调位时，单独声明返回 Delta 位属于非法配置。在 68 个 Hook 中，所有包含 Delta 位的 Hook 均合法开启了相应回调位（非法组合数 = 0）。

---

## 5. 本地证据库存与 Tier 证据梯队划分

根据本地是否存在源代码、是否存在固定块（Block 82713717）运行时字节码关联、以及是否在历史报告中完成机制审查，将 68 个 Hook 分为以下等级：

```mermaid
flowchart TD
    Total["全部 68 个 Hook 地址 (池数=164)"] --> T1["Tier 1: 已验证固定块审查 (9 个 Hook, 池数=86)"]
    Total --> T3["Tier 3: 仅元数据未知机制 (59 个 Hook, 池数=78)"]
    T3 --> Deg["退化样本 DEGENERATE: n < 5 (63 个 Hook, 占总数 92.65%)"]
    T3 --> Dead["特殊地址: 0x...dead0030 (禁止推断合约存在)"]
```

### 5.1 证据阶梯分布表
| 等级编号 | 等级定义 | Hook 数量 | 覆盖池数 | 本地源码 | 固定块 82713717 字节码 | 历史机制审查记录 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Tier 1** | 已验证固定块逐字节比对 | 9 | 86 | 是 (本地全代码) | 是 (RPC OK, Match) | 是 (T006b/T021) |
| **Tier 2** | 本地有源码但无运行时关联 | 0 | 0 | 否 | 否 | 否 |
| **Tier 3** | 仅元数据声明，机制完全未知 | 59 | 78 | 否 | 否 | 否 (`CURRENT_AND_HISTORICAL_QB1_UNKNOWN`) |

> **注**：历史 Top 10 清单中共 10 个 Hook，但在当前 3413 个池的拓扑快照中，`0x1af6269a7e53422406ff2410b8ed5590f610aacc`（PremiumLaunchHook）未被任何池子挂载（关联池数 = 0）。因此在当前快照的 68 个 Hook 中，Tier 1 实际存在 9 个，其余 59 个属于 Tier 3（差值：$10 - 1 = 9$）。

### 5.2 严禁向未知 Hook 外推已知结论
- **反例外实例**：
  - 未知 Hook `0x5eb87f69be00df39981622fd60a8de4b7837e080`（关联 7 个池）具有权限位 `0x2080`（`BEFORE_INITIALIZE` + `BEFORE_SWAP`）。
  - 已知 Top 10 Hook `0x08e52564bad99e05a694b4809f397edca417a080` 同样具有权限位 `0x2080`。
  - **铁律约束**：尽管权限掩码完全相同（差值 = 0），但 `0x5eb8...` 无任何源码与字节码，机制完全未知，**绝对禁止将 `0x08e5...` 的机制或结论外推至 `0x5eb8...`**。

### 5.3 特殊地址 `0x...dead0030` 事实说明
- 地址 `0x00000000000000000000000000000000dead0030` 被 1 个池声明为 Hook。
- 其权限位仅为 `0x0030`（`BEFORE_DONATE` + `AFTER_DONATE`）。
- **裁决结论**：该地址属于伪装或销毁标记地址，本地无任何合约证明，**禁止仅凭元数据哈希推断合约真实存在** (`INFER_CONTRACT_EXISTENCE = FALSE`)。

---

## 6. 退化检测与全部 68 个 Hook 优先级名单 (Priority Roster)

### 6.1 样本退化分析 (Degeneracy Analysis)
- 样本量判定基准：$n < 5$ 为小样本退化档。
- 在 68 个 Hook 中，关联池数 $n < 5$ 的 Hook 数量为 **63 个**（退化占比：$63 / 68 = 92.65\%$）。
- 仅有 5 个 Hook 的关联池数 $n \ge 5$（非退化有效样本数 = 5，占比 $5 / 68 = 7.35\%$）。
- **处理方式**：所有 63 个退化 Hook 均已显式赋予 `DEGENERATE` 标记，禁止纳入总体无偏统计推断。

### 6.2 排序原则
- 严格仅根据 `pool_count` 降序、`evidence_gap_score` 降序以及地址字典序排序。
- 绝不捏造任何 `$/h` 预期收益率。

### 6.3 重点 Hook 详细花名册（前 15 名）

| 排名 | Hook 地址 | 关联池数 | 关联对数 | 代币数 | 动态费用 | 权限掩码 (十六进制) | 权限位分类简述 | 证据梯队 | 退化标记 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044` | 51 | 1 | 2 | 否 (固定0费) | `0x2044` | Init + Swap + AfterSwapDelta | Tier 1 | 正常 ($n=51$) |
| 2 | `0x08e52564bad99e05a694b4809f397edca417a080` | 16 | 13 | 14 | 是 (16池动态) | `0x2080` | Init + BeforeSwap | Tier 1 | 正常 ($n=16$) |
| 3 | `0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088` | 9 | 8 | 9 | 是 (9池动态) | `0x2088` | Init + BeforeSwap + SwapDelta | Tier 1 | 正常 ($n=9$) |
| 4 | `0x5eb87f69be00df39981622fd60a8de4b7837e080` | 7 | 7 | 8 | 否 (固定10/500/3000) | `0x2080` | Init + BeforeSwap | Tier 3 | 正常 ($n=7$) |
| 5 | `0x594e8e6281edf2d363a0293a50004cf868e7a080` | 5 | 1 | 2 | 是 (5池动态) | `0x2080` | Init + BeforeSwap | Tier 1 | 正常 ($n=5$) |
| 6 | `0x4bfe12797a92acdbd89bb6a119532163ba9a6080` | 4 | 3 | 4 | 否 (固定100/500/3000) | `0x2080` | Init + BeforeSwap | Tier 3 | DEGENERATE ($n=4$) |
| 7 | `0xc52fc52698479e42f0da9a8a75296ec3871454c0` | 4 | 4 | 5 | 否 (固定1/25/1000/3000) | `0x24c0` | Init + Liq + Swap | Tier 3 | DEGENERATE ($n=4$) |
| 8 | `0xd1bcbcca41f3bdb6b4812652959c6df725ea2ac0` | 3 | 3 | 4 | 否 (固定100/500/3000) | `0x2ac0` | Init + Liq + Swap | Tier 3 | DEGENERATE ($n=3$) |
| 9 | `0xdf62b0884e37c77f35333bdc2f6eb13d77026800` | 2 | 1 | 2 | 否 (固定500/3000) | `0x2800` | Init + BeforeAddLiq | Tier 3 | DEGENERATE ($n=2$) |
| 10 | `0xf28a89af20fabdb89af9d033bb0a98d17212c880` | 2 | 2 | 3 | 否 (固定500/3000) | `0x2880` | Init + Liq + BeforeSwap | Tier 3 | DEGENERATE ($n=2$) |
| 11 | `0xfa3da20ec661aa26f9f93e4421fab6989c4b4800` | 2 | 1 | 2 | 否 (固定500/3000) | `0x2800` | Init + BeforeAddLiq | Tier 3 | DEGENERATE ($n=2$) |
| 12 | `0xf4f48bf7c0333ab56d418bdd5118d48674d6d040` | 2 | 2 | 3 | 否 (固定500/3000) | `0x2040` | Init + AfterSwap | Tier 3 | DEGENERATE ($n=2$) |
| 13 | `0xa258ae996e8c887f5cbe1e0616d864eaa60c70c0` | 2 | 2 | 3 | 否 (固定500/3000) | `0x20c0` | Init + Before/AfterSwap | Tier 3 | DEGENERATE ($n=2$) |
| 14 | `0x00000000000000000000000000000000dead0030` | 1 | 1 | 2 | 是 (1池动态) | `0x0030` | Donate Callbacks | Tier 3 | DEGENERATE ($n=1$) |
| 15 | `0x06a889870c8f83640d6816319f72e2aa579b6080` | 1 | 1 | 2 | 是 (1池动态) | `0x2080` | Init + BeforeSwap | Tier 1 | DEGENERATE ($n=1$) |

> 其余 53 个 Hook 均关联 1 个池，详细全量记录已写入 `frontier.json` 中。

---

## 7. 普查结论总结

1. **分母守恒完备**：所有池数、费用、交易对划分差值均为 0，无任何数据泄露或缺失。
2. **证据梯队断层显著**：全量 68 个 Hook 中仅有 9 个拥有本地已核验源码与链上块匹配（占比 13.24%），其余 59 个 Hook（占比 86.76%）在机制与收益可达性上完全处于未知状态 (`CURRENT_AND_HISTORICAL_QB1_UNKNOWN`)。
3. **退化比例极高**：92.65% (63/68) 的 Hook 仅覆盖 1~4 个池子，属于极度脆弱的小样本池，缺乏统计意义，已全部做退化隔离。
4. **负面发现确认**：没有任何证据支持可将已知的 9 个 Hook 行为外推至剩余 59 个 Hook。对链上未知 Hook 的收益建模必须保持保守未知判定。
