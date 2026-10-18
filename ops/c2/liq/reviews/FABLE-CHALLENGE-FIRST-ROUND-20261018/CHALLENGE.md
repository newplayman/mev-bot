# Fable 独立挑刺：RH 首轮真实套利放行判据包（2026-10-18T06:05Z，只读）

> 对象：T1L `HANDOFF_20261017_T1L_CN.md`、`T1L-SENDER-T595-A-REVIEW-20261017T0530Z/{REVIEW.md,CHANGE-SPEC-B.md}`、`T1L-ASSET-TAX-RULING-20261017T0600Z/RULING.md`（含修订 1/2）、`t1l-tax-sim-evidence-20261018/`、`t1l-posthoc-pop-20261017T0455Z/`、T595 冻结源 `candidate-final-r3/src/`、`USER-AUTH-FINAL.txt`（SHA `7d241507…` 本次重算一致）。ART HEAD `cacdb011e`。
> 本文只读产出，0 RPC、0 签名、0 改既有文件、不起草授权原文。所有数字由原件重算。
> **总判断**：(a) D′ + 代码哈希钉死是诚实且可复核的，比旧闸强；(b) 方向正确。但**现在这套包按原样跑，一笔都发不出去**——不是钱的风险，是三处"必然 0 发送"的硬伤（B1–B3）。先修这三处，再谈白名单宽窄。

---

## BLOCKER（不修就是 0 发送或原文无效；均不构成资金损失）

### B1 引擎 minProfit 与 sender 签前地板口径不一致 → 24h 全部 39 条白名单候选在签前被 `MIN_PROFIT_BELOW_SIGN_TIME_FEE_FLOOR` 拒掉
- sender 地板：`arb_runtime_adapter.py:1941-1945` → `fee = effective_fee_cap(prepared_max_fee, base_fee)`，`required = required_min_profit(measured_gas, fee)`；`arb_candidate.py:386` `effective_fee_cap = min(prepared_max_fee, 3×base_fee)`；`:389-390` `required = gas_limit_with_margin(gas) × fee + 2e13`；`record_inputs.py:189` `prepared_max_fee_per_gas_wei = 3 × baseFee`。即地板 = **1.3×gas × 3×baseFee + 2e13 wei**。
- 引擎写进 calldata 的 minProfit：24h 影子 189 条 `would_send.min_profit_wei` **逐条等于 `fee_wei + safety_margin_wei`**（= 1.3×gas × **1×**baseFee + 10% 毛利；39/39 验证相等）。
- 授权原文第 11 行："签前仅将 max_block_number 收紧……其余字段逐项相同；禁止下调 minProfit 换通过"→ sender 不能把 minProfit 抬到地板。
- 重算结果（`would-send-events-24h.jsonl` 过滤为 5 代币/27 池/纯 V3 的 39 条）：按 3× 地板 **0/39** 通过；即便 prepared_max_fee 改成 1×baseFee 也只有 **2/39**（毛利 ≥2e14 的只有 2 条）。
- 修法只有一个诚实选项：**引擎侧**（v3.1e → 下一版）把 would-send 判据与 minProfit 公式改成与 sender 同一公式（1.3×gas × 3×baseFee + 2e13），毛利不够的不出 would-send。按 24h 数据这样会剩 **10/39 条**（≈10 条/工作日）。这是影子包改动，触及原文第 1 条"搜索/报价/税闸/上限不变"的边界，**必须写进新原文**（见 B3）。不要走"sender 放宽地板"那条路——那等于用 1× 费算地板、再用 3× 费出价，status1 也可能净负。

### B2 CHANGE-SPEC-B §3.2 要从 `returnData` 解出净利，但 `executeArbN` 没有返回值 → (b) 实现出来永远 `SIM_NET_PROFIT_BELOW_MIN`
- `ArbExecutorV3.sol:90-93` `function executeArbN(ArbPlanN calldata p) external onlyOwner whenNotPaused nonReentrant { _validate(p); _execute(p); }`——无 `returns`，成功时 `returnData` 为 `0x`。
- 同节第 7 行断言写的是"事件解出的 `amount_out >= amount_in + min_profit`"，而事件是 `ArbExecutedN(uint256 legCount, uint256 amountIn, uint256 profit)`（`.sol:39`，`_execute` `.sol:160-161` 第三个字是 `afterBal - beforeBal`），没有 `amount_out`。
- 修法：净利**只能**从 `logs` 里那条唯一 `ArbExecutedN` 的第 3 个字读（与回执核对代码 `arb_runtime_adapter.py:1740-1743` 同口径：`words[0]==legs`、`words[1]==amount_in`、`words[2]>=min_profit`），`returnData` 只断言为空或忽略。spec 第 6 节的反例清单也要相应改。

### B3 现行授权原文已自行到期；新原文缺一个硬性字段
- `USER-AUTH-FINAL.txt:9`："至 20 次提交开始、任一资金帽、熔断、STOP、**2026-10-18T00:00:00Z** 中的最先到达条件即结束"。现在是 10/18 06:05Z，**本轮窗口已过**。即使其它前置今天全过，按原文也不可启用。RULING §6 列的四条新原文要素里没有"新的结束时刻"。
- 新原文至少要新增/改写（在 RULING §6 四条之外）：①新的结束时刻（≤ R2 窗口 2026-10-21T19:38:20Z）；②B1 的引擎 minProfit 公式变更作为"最小项"并钉新影子包 SHA（否则与第 1 条"报价/上限不变"冲突）；③RPC 方法白名单加 `eth_simulateV1`（只读），且写明构造约束（锚 N_obs、无 override、单 call）；④第 5 条"t2 自核后启动"要改成**谁来按**——codex 已无额度（T1L §5），若按 (A) 由用户本人在 t2-liq 执行，原文得写明；⑤第 2 条 POSTHOC "最近 20 条固定人口" 的人口 SHA 要重钉到 24h run（旧 31 条人口来自已停的 run `20261016T210926Z`），否则第 5 条终审记录引用的是过期人口。

---

## SHOULD-FIX（放行前该补，补起来便宜）

### S1 D′ 只测了"池 → EOA"一个方向；套利路径里真正发生的是"池 → 我方合约"和"我方合约 → 池"
- 原件：`t1l-tax-sim-2-20261018/0x813d…/sim-*-request.json` 三档均为 `from=0x6cA02248…（白名单外的一个池）`、`transfer(to=0xb984…owner EOA)`。我重算：hΔ = rΔ = log value = X，3/3 精确，锚 `0x567af3d`，响应 `parentHash` = 锚哈希、`number` = 锚+1，无 override——**原件本身干净**。
- 漏洞：收税代币最常见的写法是 `if (to == pair) 卖税` / `if (from == pair) 买税` / `isContract(to)` 反机器人，以及 `isExcludedFromFee[pair]`。D′ 当前只覆盖"from=池、to=EOA"。**同一 `blockStateCalls` 里加两步即可补齐，不需要 override**：R 收到 X 后，`from=R transfer(H, X)`（测"to=池"方向）；并把 R 换成我方合约地址 `0xfa63…9abe` 而不是 EOA（测 `isContract(to)`）。
- 兜底：(b) 对真实 calldata 的 `eth_simulateV1` 会在块 N 跑完整路径，税会表现为 `MIN_OUT` 回滚或利润缩水，所以这不是资金 BLOCKER；但它决定 (a) 是不是"证明"。不补就把 RULING §2.4 里"D′ 证明零税"改成"D′ 证明单方向零税，双向由 (b) 兜底"。

### S2 代码哈希钉死漏了代理的实现槽
- CHANGE-SPEC-B §3.1 只做 `eth_getCode(addr)` 的 keccak 与登记值比对（代理地址 + 实现地址各一份）。EIP-1967 升级改的是**实现槽指向**，代理 runtime 不变、旧实现地址上的代码也不变 → 两个哈希都对，行为已换。三个代币里两个是 EIP-1967（RULING 修订 2.1 表）。
- 修法：`prepare` 对 EIP-1967 代理同时 `eth_getStorageAt(proxy, 0x360894a1…, hex(N))`，要求等于登记的实现地址；EIP-1167 的目标在字节码里，现有 getCode 比对已够。(b) 的真实模拟会在 N 执行新实现，升级后若有税会当场暴露，所以仍是 SHOULD-FIX 而非 BLOCKER。

### S3 (b) 的新鲜度链条：maxBlock = N_obs+1 与 RH ~114 ms 出块，签前多了 1 次 `eth_simulateV1` + 3 处 refresh
- 影子记录 `max_block_number − block = 8`（39/39），sender 收紧为 N_obs+1（原文第 11 行）。RH 出块 ~8.8 块/s。签前链路现在是：候选（~4 ms）→ `prepare` 的 5–11 次 `eth_getCode` → `eth_simulateV1` → 3 个 refresh 点各再来一遍（CHANGE-SPEC-B §5 自估"每笔 <50 次读"）→ 签名 → 提交。若总和经常 >100 ms，tx 落在 N_obs+2 → `BLOCK_TOO_HIGH`（`.sol:138`，在闪贷前回滚，gas 小、≈1e12 wei/次）→ 连续 10 次就触发熔断、本轮结束，**一笔有效尝试都没发出**。
- 修法：实盘 readonly 全路径（原文第 3 条本来就要跑）必须**报出"候选块 → 签名完成"的耗时分布**，并与 1 个块时间比；refresh 的三次重复模拟合并成一次（spec §3.3 允许"净利可不同"，没必要跑三次）。若中位 >80 ms，新原文应允许 N_obs+2（代价：陈旧 1 块、全额 gas 回滚风险上升）。这是用户的取舍，先把数字量出来。

### S4 B1 修完后首轮候选量会掉到 ~10 条/工作日，而 10/18–19 是周末
- 24h 样本的小时分布：`21Z` 11 条、`03Z` 9 条、`15Z` 6 条，其余小时 0–3 条；工作日盘中集中。ASSESSMENT_20261015 §1：周末全市场 ≈ $35/天。
- 含义：20 次尝试在周末可能要 2–3 天才凑齐，R2 窗口 10/21 19:38Z 到期。新原文的结束时刻应覆盖到 10/20（周一）美股盘中，或接受"周末只跑几笔"。不要为凑次数放宽白名单。

### S5 期望值：这一轮按设计大概是零和，不是赢钱轮
- 39 条：净利中位 `1.79e13`、费用中位 `1.39e13`、毛利中位 `4.6e13` wei；毛利 ≥2×费 21/39、≥3×费+2e13 仅 10/39。按 B1 修后的 10 条口径，单笔赢 ≈ +3–25e13 wei（$0.07–0.6），输（status0 全额回滚）≈ −1.3e13 wei。胜率先验 14–50%（K1-7D `k_entity_arb_like` 中位 2，一半事件 k=1）。
- 用户目标是"一笔 status1 净正"，不是本轮净正——这个目标在 20 次内达成概率高（p=0.14 → 95%，p=0.33 → 99.97%），但**连续 10 次回滚熔断**在 p=0.14 时有 ≈22% 概率在首个 10 笔内触发、0 赢收场。写进终审记录的预期里，别让用户以为 20 笔 = 20 次机会。

---

## NOTE（记录即可）

- N1 `transferFrom` 未测（RULING 2.4 已写）。补充一个事实：路径里唯一的 `transferFrom` 是 **Morpho 闪贷回收 WETH**（Morpho Blue `flashLoan` 用 `safeTransferFrom(msg.sender…)` 收回；合约 `.sol:188` 只做 `_safeApprove`）。WETH `0x0bd7` 是代理 + 实现，D′ 只测了 `transfer`。(b) 的完整模拟覆盖这一步，接受。
- N2 `eth_simulateV1` 模拟块 `baseFeePerGas = 0x0`（原件响应可见）、`validation:false`。任何读 `block.basefee`/`tx.gasprice` 的合约逻辑在模拟里与链上不同。V3 池与这 5 个代币都不读它（反汇编辅助扫描未见 `BASEFEE`/`GASPRICE` 的结论请提取方补一行），但这也是为什么**模拟的 gasUsed 不能当 L1 费依据**——现有 `estimateGas` 口径（`gas_policy rh_l1_included: true`，`record_inputs.py:120-122`）保留即可。
- N3 (b) 断言里 `calls[0].logs` 的"恰好一条 ArbExecutedN"要同时断言 `address == config.contract`（spec 已写）且 `topics[0]` 等于 `keccak("ArbExecutedN(uint256,uint256,uint256)")`——事件无 indexed 参数，三个字全在 `data`（回执核 `:1738` 正则 `0x[0-9a-fA-F]{192}` 同口径），spec 别写成 topic 解码。
- N4 RULING 修订 2.2 把 27 池的 `code_hash` 当钉死值，27 池至少 7 种不同哈希（`0x8804…`、`0xda57…`、`0x3298…`、`0xede1…`、`0x700c…`、`0xaa51…`、`0x835e…`…），即多种 V3 分叉实现。REVM 真实执行器已覆盖报价差异，接受；但终审记录里请注明"多实现、未逐实现审源码，靠真实模拟兜底"。
- N5 D′ 的持币方 H 选的是一个池（`0x6cA02248…` 在 universe 内、不在 27 池白名单内）。若代币对 AMM 对免税，D′ 从池出发会看不到税。S1 的反向腿顺带解决；或 H 换成非池持币大户。
- N6 (a) 的证据锚块 N=90681149（10/17 05:28Z）；首轮在 10/18 之后发送。代码哈希钉死使之不绑时间，接受；但 **S2 不补，这个"不绑时间"的说法对两个 EIP-1967 代币不成立**。
- N7 24h 影子 `discovery.status = Truncated`、`deadline_hit` 普遍（样本首条 `cycles_enumerated 31`、`candidates 4`）；候选是"看到的最好"不是"最好"。对放行无影响，对收益预期有影响。
- N8 我在 10/16 评审（`ADVISOR_REPLY_20261016_FABLE_FIRST_PROFIT_CN.md` B 步 3）写的是"复用 smoke 的 Python 发送路径 + 日 gas ≤$2、≤20 笔"。现在这套包比那条路径多了 (a)(b) 两道闸，闸本身我接受；但 B1–B3 说明它**还没被端到端跑过一次**。放行前置第 3 条的"实盘机同正式 CLI readonly 到签名前全路径 PASS"必须用**真实 24h 候选**跑，不是 fixture——跑过一次，B1 和 B2 当场就会暴露。

---

## 一句话给一级
按 B1→B2→B3 顺序：先让引擎的 minProfit 用 sender 同一公式重新出 would-send（看还剩几条/天），再把 spec (b) 的净利来源改成事件、`returnData` 不解码，然后让 c2/agy 起草带新结束时刻与上述 5 项的原文；S1/S2 各是几十行、一次 eth_simulateV1 多两步调用的事，顺手补上。都做完，再做一次真实候选的 readonly 全路径，拿到"候选→签名完成"耗时分布后，才轮到用户贴原文。
