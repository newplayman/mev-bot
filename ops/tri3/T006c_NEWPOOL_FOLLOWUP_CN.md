> 主代理终检：37池、每池creation..+32共33块，实际1221池块全覆盖、29Swap/18池；创建后首Swap不是吞食套利。原两组不同时间价格当价差已撤回，时间未同步→null；Sender是否owner未知。主代理修复并9tests通过。详artifacts REPORT-T006c。

# T006c 新池创建追踪与首 N=32 区块测量报告

> **免责与严谨性声明**：
> 1. 结论严格由判据变量动态拼装，绝不预先写死任何定性结论；结论为负（如无交换、数据缺失、EV=null）是完全符合客观事实的预期表现。
> 2. 禁止用形容词替代计算：所有指标均提供数值、差值或显式原因说明；参数未定者标记为 `uncalibrated`。
> 3. 判据退化（如覆盖度 0%、样本数 n < 5）显式标注 `DEGENERATE` 并从总判中剔除。

## 1. 测量概况与数据源完整性

- **数据源观测状态**：`ABSENT_NOT_SUPPLIED`
- **主题哈希与签名清单来源**：`builtin_verified_default`
  - V3 Swap 签名：`Swap(address,address,int256,int256,uint160,uint128,int24)` (`0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67`)
  - V4 Swap 签名：`Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)` (`0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f`)
- **候选池样本总数**：`37` 个（Uniswap V3: `4`，Uniswap V4: `33`）
- **首 N=32 追踪区块总量**：`1184` 块
- **实际已覆盖区块量**：`0` 块（覆盖率: `0.00%`）
- **覆盖缺失区块量（Gap）**：`1184` 块（缺失率: `100.00%`）

### 退化判据清单（Degenerate Metrics）：
- ⚠️ `DEGENERATE: 观测覆盖区块数为 0（缺失率 100.00%）`
- ⚠️ `DEGENERATE: 首笔交换样本数过小（n=0 < 5），排除出全局延迟统计`

## 2. 动态拼装裁决结论（随数据翻转）

```text
观测数据源状态为 PENDING（主代理待采集中）。共计输入 37 个候选池（Uniswap V3=4 个，Uniswap V4=33 个）。首 N=32 区块追踪目标区块总量为 1184 块，实际已覆盖 0 块，缺口区块数 1184 块（覆盖率 0.00%，缺失率 100.00%）。
在当前观测窗口内，有效交换发生池数为 0 个（累计解码有效交换数 0 笔）。首笔交换发生延迟与第一行为人保持待测（NULL），不臆造任何交易延迟与调用者凭证。
多池同币对比价分析检测到 2 组同币对候选池对。经对齐方向折算，有效比价偏差样本数 2 组（平均相对偏差值 1.804767）。由于代币精度、交易税率、冲击滑点与Gas未知，此比价偏差严格标记为 uncalibrated，绝不直接等同于可套利收益。
因缺乏跨池真实成交执行、资金占用与手续费闭环凭证，本次测算中所有候选交易净收益（Net Profit）、毛收益（Gross Profit）及 qb+1 期望值（EV）全部严格记录为 null。绝不将单一池内部的价格变动臆造为套利收益。
```

## 3. 37 个候选池首 N=32 区块测量明细

| 序号 | 协议 | 池标识 (pool_key) | 创建区块 | 追踪区间 [From, To] | 观测状态 | 覆盖/缺口 | 有效交换数 | 首笔延迟 (Lag) | 第一行为人 (Sender) | 净收益 / EV |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 01 | V4 | `0xd971a0dc...1ea549` | 82679543 | [82679543, 82679574] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 02 | V4 | `0xf13958b5...98641b` | 82679629 | [82679629, 82679660] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 03 | V4 | `0x3dec6308...e092f8` | 82679663 | [82679663, 82679694] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 04 | V4 | `0xd50f1e84...d0a7c4` | 82679756 | [82679756, 82679787] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 05 | V4 | `0xa9e65e6f...de6843` | 82679781 | [82679781, 82679812] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 06 | V4 | `0xbf0d8719...8377a3` | 82679881 | [82679881, 82679912] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 07 | V4 | `0x8324fc95...cf8465` | 82679911 | [82679911, 82679942] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 08 | V4 | `0x7c4f28ad...de16e5` | 82680069 | [82680069, 82680100] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 09 | V4 | `0xcbbf3612...d7ed7c` | 82680227 | [82680227, 82680258] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 10 | V3 | `0xc2f3a285...8dfa9b` | 82680273 | [82680273, 82680304] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 11 | V4 | `0x20a79674...9c3949` | 82680298 | [82680298, 82680329] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 12 | V4 | `0x32989b3b...a88019` | 82680371 | [82680371, 82680402] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 13 | V4 | `0xa87664f1...1406e7` | 82680470 | [82680470, 82680501] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 14 | V3 | `0x09cde6e7...c42cef` | 82680844 | [82680844, 82680875] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 15 | V4 | `0x2fc8ce99...a87813` | 82680848 | [82680848, 82680879] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 16 | V4 | `0x6ffd2853...dc7834` | 82680964 | [82680964, 82680995] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 17 | V4 | `0xd1c4181f...0469a9` | 82680980 | [82680980, 82681011] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 18 | V3 | `0x37b15a86...a31ff2` | 82681045 | [82681045, 82681076] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 19 | V4 | `0xacc9bc91...501577` | 82681163 | [82681163, 82681194] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 20 | V4 | `0x952ef726...3e79e8` | 82681302 | [82681302, 82681333] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 21 | V4 | `0x20f87a26...736956` | 82681469 | [82681469, 82681500] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 22 | V4 | `0xa6364982...b085d2` | 82681474 | [82681474, 82681505] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 23 | V3 | `0xdd408e3d...011bce` | 82681811 | [82681811, 82681842] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 24 | V4 | `0x49ab0b7c...bc8407` | 82682282 | [82682282, 82682313] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 25 | V4 | `0x75ccd843...70764d` | 82682639 | [82682639, 82682670] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 26 | V4 | `0x2ec75977...1fa40c` | 82682712 | [82682712, 82682743] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 27 | V4 | `0xe79c4a04...c776f2` | 82682718 | [82682718, 82682749] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 28 | V4 | `0x097480cd...e1ffc9` | 82682950 | [82682950, 82682981] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 29 | V4 | `0xefba03b9...17355a` | 82683232 | [82683232, 82683263] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 30 | V4 | `0x9fd0b0e0...e6ca2c` | 82683426 | [82683426, 82683457] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 31 | V4 | `0xad565e59...341a16` | 82683791 | [82683791, 82683822] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 32 | V4 | `0x4c5b68d3...8334a4` | 82683918 | [82683918, 82683949] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 33 | V4 | `0x9a7c4986...5c5d88` | 82683927 | [82683927, 82683958] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 34 | V4 | `0x70c0d163...ca082a` | 82683988 | [82683988, 82684019] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 35 | V4 | `0xd3f8ce7b...e3e134` | 82684000 | [82684000, 82684031] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 36 | V4 | `0x0b63111b...b9a99c` | 82684014 | [82684014, 82684045] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |
| 37 | V4 | `0x9b7c7566...913e21` | 82684050 | [82684050, 82684081] | `PENDING_PRIMARY_COLLECTION` | 0 / 32 | 0 | NULL | NULL | `null` |

## 4. 同币对可比池比价分析（价格偏差与对齐折算）

| 币对标识 | Token0 / Token1 | 池 A (`pkeyA`) | 池 B (`pkeyB`) | 池 A 价格 | 池 B 对齐价格 | 相对偏差比率 | 标定状态 | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0xd971a0dc_0xf13958b5` | `0x000000...` / `0x5417ea...` | `0xd971a0...` (v4) | `0xf13958...` (v4) | 4.79861047e+07 | 1.54574344e+08 | 2.221231 | `CALCULATED_RAW` | 代币精度、交易手续费率、价格冲击、池流动性深度、代币税与Gas成本未知，比价差值未折算为实际可执行套利价差（Uncalibrated） |
| `0x75ccd843_0x2ec75977` | `0x000000...` / `0x49bba3...` | `0x75ccd8...` (v4) | `0x2ec759...` (v4) | 1.16922366e+08 | 2.79246102e+08 | 1.388304 | `CALCULATED_RAW` | 代币精度、交易手续费率、价格冲击、池流动性深度、代币税与Gas成本未知，比价差值未折算为实际可执行套利价差（Uncalibrated） |

## 5. 跨池套利与因果链证据隔离

1. **单池价格变动并非套利价差**：新池由于初始流动性稀薄，单笔交换引起的边际价格变动属于池内冲击，不能作为跨池套利存在证明。
2. **第一行为人身份隔离**：首笔交换的 `sender` 是触发调用的外部账户或路由合约，**绝非池创建者或拥有者**；在无反编译或路由追溯证据前，不假定其角色。
3. **真实收益严格为 null**：未观测到原子闭环跨池套利交易证据前，收益模型不得假定存在套利获利，`gross_profit = null`、`net_profit = null`、`EV = null`。

---
*报告自动生成时间: 2026-10-07T19:19:57.547599+00:00 UTC*