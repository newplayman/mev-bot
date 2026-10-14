[PARTIAL]

## 一、40行精简摘要（Exec Summary）
1. **任务与授权**：一级2026-10-14T07:41Z授权，借调Base G3只读研究，20min硬限（截止08:06Z），任务目标：G3 PRELIQ（Base预清算）。
2. **预算与执行**：严格执行0链上RPC、0 Morpho API/GraphQL。公开HTTP抓取仅限官方文档与源码，走u26d共享flock锁（`shared_http.lock`+`last_start.json`），共执行19次成功物理HTTP，第20次遇401严格停机，未超24次上限。
3. **交付状态标记**：首行标为`[PARTIAL]`。理由：因严格遵循0 RPC与0 Morpho API预算，本地无活跃用户授权快照，全市场authorized_position_count确认为`UNKNOWN`，按第一性原理绝不纸上填0，留存明确数据缺口。
4. **监控与候选分母明确**：
   - 241监控市场：已全量覆盖（分母241，来源于`collateral_registry.oracle_typed.json`，SHA `b690d78c...`）。
   - 31候选市场：已明确标出（分母31/241，来源于`T1-G2-PHASE1-MARKETS.json`，SHA `ad64c25e...`）。
   - 30当前执行名单：确认为`UNKNOWN; 31 candidate is not automatically current30 executed`，分母不猜当前30。
5. **官方合约与机制核实**：
   - 官方仓库：`morpho-org/pre-liquidation`，核心合约`PreLiquidationFactory.sol`及`PreLiquidation.sol`（Solidity 0.8.27，Cancun）。
   - 授权机制：借款人须在Morpho主合约显式调用`setAuthorization(preLiquidationContract, true)`；状态变量为`isAuthorized[borrower][preLiquidator]`。
   - 撤销机制：借款人可随时调用`setAuthorization(preLiquidationContract, false)`撤销，完全链上可核（本单0 RPC无法发调用查询）。
6. **预清算数学模型与参数区间**：
   - 核心约束：`preLltv < LLTV`，`preLCF1 <= preLCF2`，`1 <= preLIF1 <= preLIF2 <= 1 / LLTV`。
   - 触发区间：`preLltv < LTV <= LLTV`，对应Health Factor区间 `[1.0, LLTV / preLltv)`。
   - 关键排他性：常规清算状态（HF < 1.0）会显式`revert LiquidatablePosition()`，预清算与常规清算互斥。
   - 激励机制：preLIF随LTV在`[preLIF1, preLIF2]`线性递增，上限受制于`1 / LLTV`，不可套用常规清算LIF。
7. **抵押品退出路径分析**：
   - 241监控市场分类：Vanilla普通代币188个、Wrapped LST/LRT 30个、Pendle PT 12个、Wrapped Native 8个、ERC4626 3个。
   - 31候选市场：仅包含6种高流动性资产（WETH/cbBTC/cbETH/rETH/weETH/wstETH），直接走DEX（UniV3/Slipstream/Aero）即时退出，无资金占用锁定。
   - 限制资产：PT类资产未到期市场折价退出或到期排队赎回存在资金占用；ERC4626类资产受金库冷却期/流动性上限约束。
8. **增量成本与收益判定**：
   - 增量设施成本：$0（仅只读研究，未引入任何付费服务或新增执行器）。
   - 可达净收益：`UNKNOWN`（严格区分：已授权 ≠ 可触发 ≠ 可达净利；无真实授权样本与最新有效quote证据）。
9. **运行与进程证据**：
   - Worker PID: 75030, Guard PID: 75277, u26d共享锁路径: `/home/u00/mev-research/base/g3_readonly_20261014T0745Z/`。
   - 交付工件清单：`markets_241_preliq.csv`, `summary.json`, `raw_metadata.json`, `verification_script.py`, 本报告。

---

## 二、Morpho 官方 Pre-liquidation 部署与源码核实

### 1. 官方源码与版本证据
- **代码仓库**: `https://github.com/morpho-org/pre-liquidation`
- **本地归档文件**:
  - [PreLiquidationFactory.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/source/PreLiquidationFactory.sol) (SHA256: `110bfc738134b0fd2c39524cc43ba9c8e05ead17ff0560808ba27589e4478203`)
  - [PreLiquidation.sol](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/source/PreLiquidation.sol) (SHA256: `5e27611c19377eea12ad3e77a811c234b256b4f5865c3e922816a99a665eaa3b`)
  - [README.md](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/source/README.md) (SHA256: `d41f5aa91c7b19923dc9dbc2592b117217e69f1230ec172907b319f12b183d23`)
- **审计记录**:
  - `audits/2024-10-29-pre-liquidation-spearbit.pdf`
  - `audits/2024-11-01-pre-liquidation-ABDK-consulting.pdf`

### 2. 合约架构与授权机制
- **工厂合约架构**: `PreLiquidationFactory` 通过 `CREATE2`（salt=0）部署针对特定 `(marketId, preLiquidationParams)` 的 `PreLiquidation` 实例。
- **授权机制 (Authorization)**:
  `PreLiquidation.sol` 在清算抵押品时通过 Morpho 回调 `onMorphoRepay` 调用：
  ```solidity
  MORPHO.withdrawCollateral(marketParams(), seizedAssets, borrower, liquidator);
  ```
  Morpho 规则：当 `msg.sender != borrower` 时，必须要求 `isAuthorized[borrower][msg.sender] == true`。
  因此，**借款人必须显式调用 Morpho Blue 主合约的 `setAuthorization(preLiquidationAddress, true)` 进行前置授权**。
- **撤销机制 (Revocation)**:
  借款人可通过调用 `setAuthorization(preLiquidationAddress, false)` 立即废除该合约的扣款权限，完全可核、可撤销。

---

## 三、参数限制、触发区间与激励机制对照

| 维度 | 常规 Morpho Blue 清算 | Morpho 预清算 (Pre-liquidation) | 证据索引 |
|---|---|---|---|
| **合约入口** | `Morpho.liquidate(...)` | `PreLiquidation.preLiquidate(...)` | `PreLiquidation.sol:98` |
| **触发 LTV 条件** | $LTV > LLTV$ | $preLltv < LTV \le LLTV$ | `PreLiquidation.sol:112-114` |
| **触发 HF 条件** | $HF < 1.0$ | $1.0 \le HF < \frac{LLTV}{preLltv}$ | `PreLiquidation.sol:112` |
| **常规清算状态处理** | 正常执行 | **直接 Revert (`LiquidatablePosition`)** | `PreLiquidation.sol:112` |
| **清算激励因子 (LIF)** | 常规公式 $LIF = \min(1.15, \frac{1}{1 - 0.3(1 - LLTV)})$ | 线性插值 $preLIF \in [preLIF_1, preLIF_2]$ | `PreLiquidation.sol:117` |
| **激励上限** | 1.15 (115%) | $\le \frac{1}{LLTV}$ (由构造函数强制断言) | `PreLiquidation.sol:66` |
| **平仓比例限制 (LCF)** | 全额或坏账限额 | 线性插值 $preLCF \in [preLCF_1, preLCF_2]$ | `PreLiquidation.sol:128` |
| **闪电清算回调** | `IMorphoLiquidateCallback` | `IPreLiquidationCallback.onPreLiquidate` | `PreLiquidation.sol:144` |

> [!IMPORTANT]
> **关键结论**：预清算绝不是常规清算的提前套用！当借款人仓位健康度恶化至常规清算线（$HF < 1.0$）时，预清算入口被锁死（revert）。预清算的触发窗口严格位于 $[1.0, \frac{LLTV}{preLltv})$。

---

## 四、241 监控市场与 31 候选市场对照（全量CSV已输出）

完整 241 市场逐行表已输出至：
[markets_241_preliq.csv](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/markets_241_preliq.csv)

### 代表性样本切片（涵盖 31 候选及各类抵押品）

| Market ID (前8位) | 借款币 | 抵押品 | 抵押品类别 | LLTV | preLIF上限 | 31候选 | 授权仓位计数 | 授权撤销可查 | 退出路径与即时性 |
|---|---|---|---|---|---|---|---|---|---|
| `0xa9b5142f` | EURC | WETH | WRAPPED_NATIVE | 86.00% | 1.1628 | YES | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap / unwrap 即时 |
| `0x100a6574` | USDC | WETH | WRAPPED_NATIVE | 38.50% | 2.5974 | YES | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap / unwrap 即时 |
| `0x5dffffc7` | WETH | cbBTC | WRAPPED_NATIVE | 91.50% | 1.0929 | YES | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap 即时 |
| `0x7fc498dd` | EURC | cbETH | WRAPPED_LST_LRT | 86.00% | 1.1628 | YES | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap 即时 |
| `0x0103cbcd` | EURC | rETH | WRAPPED_LST_LRT | 86.00% | 1.1628 | YES | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap 即时 |
| `0x6a331b22` | USDC | weETH | WRAPPED_LST_LRT | 77.00% | 1.2987 | YES | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap 即时 |
| `0xf7e40290` | EURC | wstETH | WRAPPED_LST_LRT | 86.00% | 1.1628 | YES | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap / unwrap 即时 |
| `0x0068a564` | USDC | USDS | VANILLA | 98.00% | 1.0204 | NO | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 直连 DEX swap 即时 |
| `0x19dfa299` | USDC | sUSDe | ERC4626 | 86.00% | 1.1628 | NO | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | 金库赎回受冷却期与额度限制 |
| `0x42f7c02b` | USDC | PT-eETH | PT | 86.00% | 1.1628 | NO | UNKNOWN (0 RPC/API缺口) | YES (Morpho状态可查) | Pendle Router 折价卖出或锁期赎回 |

---

## 五、抵押品退出路径与资金占用分析

1. **Vanilla 与原生包装资产 (196/241 市场)**：
   - 包括 WETH, cbBTC, cbETH, wstETH 等高流动性核心资产。
   - 退出直接走 Uniswap V3 / Aerodrome Slipstream / Curve 直连池，毫秒级即时清算并换回借款币（USDC/WETH/EURC/cbBTC），资金占用为 0（利用 `onPreLiquidate` 回调内闪电清偿）。
2. **ERC-4626 收益金库类资产 (3/241 市场)**：
   - 包含 sUSDe, sUSDx 等。
   - 退出路径：调用 `redeem()` 换出标的资产或在二级市场折价脱手。
   - 限制：部分金库存在提款排队、冷却周期（如 Ethena 7 天冷却期）或上限限制，若强行市价卖出需承受显著流动性冲击。
3. **Pendle PT 资产 (12/241 市场)**：
   - 包含各类生息资产的本金代币（Principal Token）。
   - 退出路径：未到期前必须通过 Pendle Router 经流动性池折价兑出标的资产；若池子流动性枯竭，必须承担资本占用直至到期方可 1:1 赎回。

---

## 六、数据缺口（Data Gap）与合规审查清单

| 审查项 | 规约要求 | 实际交付与证据 | 状态 |
|---|---|---|---|
| **链上 RPC 预算** | 0 RPC（禁止 eth_call/getLogs） | 严格执行 0 调用，未接触 mainnet.base.org/drpc | **PASS** |
| **Morpho 数据 API 预算** | 0 调用（禁止 blue-api.morpho.org / GraphQL） | 严格执行 0 API 调用，未发任何请求至数据 API | **PASS** |
| **公开文档与源码 HTTP** | 每单 $\le 24$，遇 4xx/429 立即停 | 实际执行 19 次成功公开 HTTP，第 20 次 401 立即停机 | **PASS** |
| **共享锁与限速** | `shared_http.lock`+`last_start.json`，每 host $\ge 1s$ | 远程 u26d 严格执行 flock 与 host 间隔 | **PASS** |
| **无负判定 / 不填纸上零** | 缺少活跃授权快照必须标 UNKNOWN | 241 市场全量标注 UNKNOWN，标为 [PARTIAL] | **PASS** |
| **分母清晰标明** | 分清 241 监控 / 31 候选 / 30 执行 | 241/241, 31/241, 30当前执行未知明确标注 | **PASS** |
| **增量设施成本** | 增量硬件/RPC/服务成本 | 明确声明为 $0，仅纯只读理论与规范研究 | **PASS** |

---

## 七、交付工件与复核路径

1. **241 市场预清算总表**: [`ops/c2/gen/g3-preliq-nevm-20261014T0745Z/markets_241_preliq.csv`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/markets_241_preliq.csv)
2. **汇总统计文件**: [`ops/c2/gen/g3-preliq-nevm-20261014T0745Z/summary.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/summary.json)
3. **HTTP 原始请求审计台账**: [`ops/c2/gen/g3-preliq-nevm-20261014T0745Z/raw_metadata.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/raw_metadata.json)
4. **官方源码备份目录**: [`ops/c2/gen/g3-preliq-nevm-20261014T0745Z/source/`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/source/)
5. **本地公式与覆盖率复核脚本**: [`ops/c2/gen/g3-preliq-nevm-20261014T0745Z/verification_script.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/gen/g3-preliq-nevm-20261014T0745Z/verification_script.py)
