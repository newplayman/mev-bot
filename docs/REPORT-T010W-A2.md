# [DONE] T010W-A2 设计定稿与执行合约可达性报告

**任务编号**：T010W-A2  
**工作树**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-a`  
**分支**：`r20/feed-w3leg-design`  
**基准 Commit**：`39f4ec21bab404af5c1d7ce4f164229f2a235252`  
**执行合约基准 Commit**：`3b680a29b76da75ee220a7ee78ab8a81decad0a0`  
**产物目录**：`ops/t2/feed/T010W-logs/a-stage2`  
**时间**：2026-10-08 16:10Z  

---

## 1. 核心结论与事实判定 (Fact-Based Summary)

1. **实盘合约多跳执行支持判定为负 (VERDICT_NEGATIVE)**：
   - 经逐行核查实盘合约 `contracts/ArbExecutorV2.sol`，结构体 `ArbPlan` (L201–220) 仅包含 `legA` 与 `legB` 2 个 leg 字段（距 3 跳差值 1），代币仅包含 `tokenQuote` 与 `tokenBase` 2 个币；
   - 闪电贷回调 `onMorphoFlashLoan` (L443–480) 中 `_executeLeg` 仅被调用 2 次（距 3 跳差值 1），硬编码为 2 腿顺序流；
   - 状态守卫 `executeArbGuarded` (L352–405) 仅提取与验证 2 个目标池 (`poolA`, `poolB`)，传入第三池即触发 `GUARD_NOT_IN_PLAN` 回滚；
   - 核心防盗断言 `_executeArbCore` (L411–425) 仅检查 `tokenBase` 余额不减少，缺少对 3 腿中第二个中间代币的余额防盗断言；
   - `bytes` 长度（20/32/96/160）仅用于适配不同 DEX 协议（V3/V2/V4）的 ABI 编码宽度，单条 `leg` 仅编码单个池，不代表多跳路由。
   - **结论**：当前部署实盘合约 100% 不支持 3 腿套利执行。本阶段聚焦于引擎离线候选发现、报价与影子模拟；实盘必须待主脑复审合约升级后方可成行。

2. **工作树与协作方实际状态存证**：
   - **Stage 1 A 历史**：Stage 1 因网络连接中断（`a-agy.log` 记录 `Remote end closed`），任务未完成且未伪造提交。本次 Stage 2 在同级工作树平滑续作完成；
   - **工作树 C 现状**：C 存在 12 个未提交/未暂存文件（HEAD 仍在 `39f4ec21`），测试套件未全量闭合，客观报告其为未完成原型，严禁粉饰其测试通过；
   - **工作树 B 现状**：B 阶段出现 6640/6411 与 4308/1139 统计口径冲突，已在本次 Adapter 规范中将池范围收敛为正式 Watchlist（1139 池）。

---

## 2. 合约源码逐行核验留证 (`contracts/ArbExecutorV2.sol`)

| 检查项 | 源码行号 (File:Line) | 代码实录 / 字段提取 | 判定与差值计算 |
|---|---|---|---|
| **计划结构体** | `contracts/ArbExecutorV2.sol:201-220` | `bytes legA; bytes legB; address tokenQuote; address tokenBase;` | 实际 legs=2，距 3 跳缺口 1；实际 tokens=2，缺口 1；`has_leg_c = false` |
| **执行回调** | `contracts/ArbExecutorV2.sol:443-480` | L460: `out1 = _executeLeg(firstLeg, ...)`<br>L464: `out2 = _executeLeg(secondLeg, ...)` | 实际调用 `_executeLeg` 2 次，距 3 跳缺口 1；硬编码单资产往返 |
| **守卫校验** | `contracts/ArbExecutorV2.sol:352-405` | L364: `(poolA, ...) = _extractLegTarget(plan.legA)`<br>L365: `(poolB, ...) = _extractLegTarget(plan.legB)`<br>L380: `tgt == poolA \|\| tgt == poolB` | 目标池仅覆盖 2 个，第三跳池无法配置 Guard，强配即报 `GUARD_NOT_IN_PLAN` |
| **余额保护** | `contracts/ArbExecutorV2.sol:411-425` | L412: `baseBefore = _balanceOf(plan.tokenBase)`<br>L424: `require(_balanceOf(tokenBase) >= baseBefore)` | 仅保护 1 个中间代币余额，三跳需要保护 2 个中间代币 |
| **Bytes 长度解析** | `contracts/ArbExecutorV2.sol:716-746` | L718: `len >= 160` (V4)<br>L722: `len == 96` (V2)<br>L735: `len == 20` (V3 packed)<br>L739: `len == 32` (V3 word) | 长度分支共 4 处，仅用于 DEX 种类区分，单条 leg 为单池交互参数，非多跳 path |

---

## 3. 支持池型与 Census 边界 (Fail-Closed 原则)

根据 `ops/t2/census/T010_INTERIM.md`：
1. **标准 Uniswap V3 工厂** (`0x1F98431c8aD98523631AE4a59f267346ea31F984`)：
   - 样本量：155 条已知记录、55 个池组合；
   - 净利润：10.86168649135 USD；
   - 占 6 段 6640 条对手记录的极小比例（约 2.3%）。
2. **Generic V3 / Ramses 边界**：
   - Ramses 的 `slot0` 第 6 字段为 `uint24`（实测链上值 `50000`），标准 Uniswap V3 的 `slot0` 第 6 字段为 `uint8 feeProtocol`；
   - 标准 quoter 若强行解码 Ramses，会直接回滚或字段错位；
   - **严格 Fail-Closed**：若 quoter 无法精确覆盖特定 fork，必须拒绝该候选，严禁冒称“全量 V3 支持”。
3. **退化判据检测**：
   - 标准 V3 样本数 $n = 155 \ge 5$，状态标为 `VALID`，未发生样本不足退化。

---

## 4. 离线 Adapter 契约与运行约束

已交付设计规范文档 `docs/THREE_LEG_ENGINE_DESIGN_CN.md` 与接口规范 `docs/integration-contract.json`：
1. **Watchlist 真实图收敛**：
   - 强制限定在当前生产 1139 个白名单池构建邻接表，杜绝历史未剪枝池带来的假阳性枚举；
2. **Canonical Touched 闭包**：
   - 至少有 1 个池属于当前块日志触及的白名单池，否则当前块候选为空；
3. **旋转、反向与借贷资产规则**：
   - 顺时针旋转 $(P_0, P_1, P_2)$ 取字典序最小池对齐为 `canonical_key` 实施同向去重；
   - 逆时针反向 $(P_0, P_2, P_1)$ 对应相反流动性与方向，独立保留；
   - 借贷资产必须支持 Morpho 闪电贷（当前主要为 WETH）。
4. **硬预算与显式截断**：
   - 单块预算上限：64 个候选；
   - 超过 64 时强制截断，显式输出 `candidates_truncated = true` 与实际枚举总数，禁止隐式瞒报。
5. **Gas 与净利不可达原则**：
   - Robinhood Nitro 链上三腿真实 gas 成本尚未测量；
   - 标为 `UNKNOWN_THREE_LEG_GAS` 时，**严禁产出可执行净利 (Net Profit)**，净利字段必须标为 `UNKNOWN_CANNOT_PRODUCE`，仅允许计算毛利 (Gross Profit)。
6. **节点影子数据源与排程**：
   - 仅允许本地连接 `ws://127.0.0.1:8548` 订阅 `newHeads` 与 `logs`；
   - 严格遵守紧急禁令：严禁直连官方 feed，严禁代理绕过；
   - 节点服务必须待主脑统筹排程后启动，本次任务不启动任何节点进程。

---

## 5. 实际检验输出与留证数据

### 5.1 检验脚本输出摘录 (`validation.stdout`)
```text
=== T010W-A2 Automated Inspection & Contract Reachability ===

[Contract Analysis: contracts/ArbExecutorV2.sol]
Plan definition: line 201, legs=2 ['bytes legA;', 'bytes legB;'], tokens=2 ['address tokenQuote;', 'address tokenBase;']
has_leg_c: False
onMorphoFlashLoan: line 443, _executeLeg call count=2
  Line 460: uint256 out1 = _executeLeg(firstLeg, plan.tokenQuote, plan.tokenBase, assets);
  Line 464: uint256 out2 = _executeLeg(secondLeg, plan.tokenBase, plan.tokenQuote, out1);
executeArbGuarded: line 352, target extractions count=2
  Line 364: (address poolA, bytes32 poolIdA, bool isV4A) = _extractLegTarget(plan.legA);
  Line 365: (address poolB, bytes32 poolIdB, bool isV4B) = _extractLegTarget(plan.legB);
Length decoding branches count=4
  Line 718: if (len >= 160) {
  Line 722: } else if (len == 96) {
  Line 735: } else if (len == 20) {
  Line 739: } else if (len == 32) {
Verdict: VERDICT_NEGATIVE: ArbExecutorV2 does NOT support multi-hop (actual legs=2, shortfall=1; actual exec calls=2, shortfall=1)

[Worktree A Git Status]
HEAD SHA: 39f4ec21bab404af5c1d7ce4f164229f2a235252
Branch: r20/feed-w3leg-design
Commit 3b680a29 status: EXISTS

[Worktree C Status]
HEAD SHA: 39f4ec21bab404af5c1d7ce4f164229f2a235252, Branch: r20/feed-w3leg-engine
Uncommitted files count: 12
Verdict: VERDICT_UNFINISHED: C working tree has 12 uncommitted/untracked files (HEAD=39f4ec21bab404af5c1d7ce4f164229f2a235252).

[Stage 1 A Log Check]
Log exists: True, Connection failed: True, Reason: Remote end closed connection

[Census Boundary Data]
{
  "std_v3_known_count": 155,
  "std_v3_pool_combos": 55,
  "std_v3_net_usd": 10.86168649135,
  "ramses_boundary": "公布源码onchainbytecode与实际code对应；slot0第6字段uint24，实际50000；标准uint8拒。独立重编译NOT_RUN"
}
```

### 5.2 产物清单
1. 详细设计文档：`docs/THREE_LEG_ENGINE_DESIGN_CN.md`
2. 接入接口规范：`docs/integration-contract.json`
3. 结构化结果报告：`ops/t2/feed/T010W-logs/a-stage2/RESULT.json`
4. 真实执行日志：`ops/t2/feed/T010W-logs/a-stage2/validation.stdout`
5. 本交付总结：`ops/t2/feed/T010W-logs/a-stage2/REPORT-T010W-A2.md`
