# T068 报价腿间转账税与代币现金守恒语义审查

## 1. 冻结 Rust 源码与本地引用审计 (Frozen T051 & Own Sources)

针对冻结归档 `T051_build_inputs/source_snapshot.tar` 及基线目录 `T051_cratecheck/fixtures/baseline` 的核心 Rust 文件进行了逐字节 SHA256 与语法 AST 语义追溯：

| 源码文件路径 | 字节大小 | 代码行数 | SHA256 哈希值 | 报价跨腿语义结论 |
| :--- | :--- | :--- | :--- | :--- |
| `rh_tri/src/quote.rs` | 3,734 | 131 | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 仅串联名义输出，无接收余额检查 |
| `rh_quote/src/leg_quote.rs` | 10,100 | 341 | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | 仅单腿 AMM 数学名义输出，无转账税扣除 |
| `rh_quote/src/prescreen.rs` | 32,817 | 1,027 | `009a0a1563336cd731dabca9b8e2bfb71185e3ca0ce87ce6f03bf25c6aed4cdf` | 预筛在 USD 域事后折算税费扣减，非整型现金守恒 |
| `rh_core/src/types.rs` | 13,380 | 422 | `e947d2fe4774751c087122b5a3cc076ab6702e2c1ebece369af90fee741f3dd0` | 池与代币结构未包含转账税/FOT 字段 |
| `rh_quote/src/two_leg.rs` | 10,279 | 363 | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` | 两腿直接串联 `leg1.amount_out`，毛利为名义差值 |
| `rh_quote/src/types.rs` | 16,967 | 602 | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | 仅记录 `leg1_out`/`leg2_out` 名义整型值 |
| `rh_quote/src/tick_window.rs` | 3,385 | 102 | `5a5410a513235976073b06c953b46d7e86e3df9edd239b2717d73085d007c8d9` | 窗口状态不含余额差异追溯 |
| `rh_quote/src/unsupported.rs` | 2,334 | 75 | `6cb31a969428edf978d9bdef39b9d0f5e6b618a0efe1616cb3f0a387bed503a5` | 仅变体准入策略分支过滤 |

### 关键代码证据与控制路径定性
1. **名义串联逻辑（`rh_tri/src/quote.rs` 行 116-122）**：
   ```rust
   current_in = leg_res.amount_out;
   leg_outs[i] = current_in;
   ...
   let gross_profit = SignedU256::sub(current_in, amount_in);
   ```
   循环直接将前一腿的名义输出 `leg_res.amount_out` 作为后一腿的输入，未调用 ERC20 `balanceOf` 进行接收方余额确认，毛利直接按最终名义输出减去初始名义输入结算。
2. **两腿名义串联（`rh_quote/src/two_leg.rs` 行 205, 222）**：
   ```rust
   let leg2 = quote_one_leg(..., leg1.amount_out, ...);
   let gross_profit = SignedU256::sub(leg2.amount_out, amount_in);
   ```
3. **预筛选税费扣减机制（`rh_quote/src/prescreen.rs` 行 164, 732-736, 875-877）**：
   ```rust
   let tax_cost = size_usd.map(|s| s * (tax_deficit_bps / 10000.0)).unwrap_or(0.0);
   let net_usd = gross_usd - gas_cost_usd - tax_cost_usd;
   ```
   税费仅在 USD 价值域作为事后统一折扣（haircut）扣除，依赖外部 `tax_probe_cache`。若缓存缺失或非 `KNOWN`，则 `tax_deficit_bps` 回退为 0.0，且状态标为 `UNKNOWN`。单腿与跨腿整型执行内部不包含中间代币实际转账折损。
4. **动态费用未解析状态**：
   在 `rh_quote/src/leg_quote.rs` 行 280-282，若命中 `V4_DYNAMIC_FEE_FLAG` 且无有效费率，显式抛出 `V4_DYNAMIC_FEE_UNRESOLVED`，不执行无依据推断。
5. **控制路径判定（严禁误标 BUG）**：
   根据判定规范，本地报价（Quoting）属于无实际成交绑定的离线推演（quote nofill），且当前工作区与历史运行二进制文件之间无源码二进制绑定证据（`runtime_binary_binding=UNKNOWN`）。实际执行合约是否具有免税权限或特定路由封装尚不可知。因此，该行为定性为 `CONTROL_PATH_UNBOUND_NOMINAL_ONLY`，**严禁标记为 BUG**。

---

## 2. T009 证据源与 Ducat 源码条件事实 (T009 Reachsource Audit)

审计本地提供的 T009 证据文档与已核验合约源码：
- `REPORT-T009a.md`：1,189 字节，SHA256 `3bcfc48a3eede691f9574fc929ba07a8bbf69c0b30f0a22f08559c86e1cba730`，关联真实 Git 提交 SHA `9c3182b7ef5a924aa29e72a3d5c0ec7e11b1bef4`。
- `DucatOracleHook.sol`（地址 `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc`）：57,344 字节，SHA256 `c73e807e961eb023826f2cd0b59a9db9764bd098018111a78d99637689d86a31`。

### 提取的条件事实（Conditional Source Facts）
1. **税收规则与方向**：
   - 买入单（quote 入，DUCAT 出）：在 `beforeSwap` 按输入 quote 征收 `buyTaxBps`。
   - 卖出单（DUCAT 入，quote 出）：在 `afterSwap` 按输出 quote 征收 `sellTaxBps`。
   - 税收结算资产永远为另一侧资产（the other currency），从不对 DUCAT 征税。
2. **税率上限与免税角色**：
   - 治理上限：`MAX_TAX_BPS = 700`（7.0%）。
   - 免税映射：`taxExempt` 映射以 PoolManager 的 unlock 调用者 `sender` 为键。
3. **事实边界定性**：
   源码中存在的条件仅构成**条件性源码事实（Conditional Source Fact）**。在缺乏实时 RPC/EVM 存储快照的情况下，当前分支账户是否在免税列表中、链上实际生效税率数值均判定为 **UNKNOWN**，不构成实际税率或当前生效证明。

---

## 3. 注入式有界整型代币现金守恒模型 (Bounded Integer Model)

为评估名义报价与实际现金收益之间的差异，构建了分离各阶段转账税的有界整型模型：
- 参数范围严格限制在基点整型 $[0, 10000]$；
- 独立参数：输入托管税（`input_custody_tax`）、AMM 输出边界税（`amm_output_tax`）、跨腿中转税（`inter_leg_tax`）、最终提现托管税（`final_custody_tax`）；
- 防范重复计税（No Double Counting）：显式区分直连池转账（`direct_interleg=True`，发生 1 次扣税）与经由路由合约中转（`direct_interleg=False`，发生 2 次扣税）；
- 严禁包含 `$/h` 或 `currentprofit` 估算，仅输出相同代币整型现金差值。

### 仿真实验矩阵数值计算结果

1. **零税率基准（Zero-Tax Conservation）**：
   - 输入：1,000,000 单元，两腿比例 (105/100, 98/100)；
   - 所有税率参数均为 0 bps；
   - 名义总输出：1,029,000 单元，名义毛利：+29,000 单元；
   - 实际收到现金：1,029,000 单元，现金净利：+29,000 单元；
   - **现金损耗差值：0 单元（29000 - 29000 = 0，数值完全守恒）**。

2. **名义盈利但实际亏损反例（Counterexample: Positive Nominal vs Negative Cash）**：
   - 输入：1,000,000 单元，两腿名义比例 (105/100, 98/100)；
   - 名义第一腿输出：$1,000,000 \times 105 \div 100 = 1,050,000$ 单元；
   - 名义第二腿输出：$1,050,000 \times 98 \div 100 = 1,029,000$ 单元；
   - **名义毛利：+29,000 单元（正收益 +2.9%）**；
   - 注入真实中转税率：中间代币跨腿税率 300 bps（3.0%），最终提现税率 100 bps（1.0%）；
   - 跨腿实际入池代币：$1,050,000 - \lfloor 1,050,000 \times 300 \div 10000 \rfloor = 1,050,000 - 31,500 = 1,018,500$ 单元；
   - 第二腿池内兑换产出：$1,018,500 \times 98 \div 100 = 998,130$ 单元；
   - 最终交付提现扣税：$998,130 - \lfloor 998,130 \times 100 \div 10000 \rfloor = 998,130 - 9,981 = 988,149$ 单元；
   - **实际收到现金：988,149 单元，实际现金净利：-11,851 单元（实质亏损 -1.1851%）**；
   - **现金损耗差值：40,851 单元（名义 +29,000 减去现金 -11,851 = 40,851）**；
   - 该数值明确证明：名义报价正收益在存在转账税时代币净现金流可翻转为负。

3. **直连中转与路由双跳中转差异（No Double Counting）**：
   - 在 200 bps 中转税率下：
   - 直连单跳到账现金：$1,008,420$ 单元；
   - 路由双跳到账现金：$1,004,381$ 单元；
   - 消除重复计税差值：$4,039$ 单元（$1,008,420 - 1,004,381 = 4,039$）。

4. **地址无别名独立性（No Address Alias）**：
   - 代币 A（BaseA）与代币 B（InterB）基于合约地址独立配置；
   - 调整中间代币 B 税率 400 bps，到账现金由 1,029,000 降至 987,840 单元（差值 41,160 单元）；
   - 代币 A 的税率维持 0 bps 不受任何影响，无地址别名污染。

5. **未知税率传播（UNKNOWN Propagation）**：
   - 当中间代币税率置为 `None`（UNKNOWN）时，现金收益状态精准传播为 `UNKNOWN_TAX_PROPAGATION`，未决参数标记为 `inter_leg_tax_bps`，严禁假设为 0 或固定值。

---

## 4. 判据退化检查与隔离 (Degeneracy Reporting)

在仿真矩阵中自检并隔离退化案例，防止污染汇总裁决：
- **退化案例 1**：`amount_in = 0`，标定为 `DEGENERATE`，原因：输入金额必须大于 0；
- **退化案例 2**：兑换分母 `den = 0`，标定为 `DEGENERATE`，原因：兑换分母必须大于 0；
- 退化案例共计 2 组，均已成功识别并排除出总裁决。

---

## 5. 证据分类与操作边界 (Evidence Taxonomy & Boundaries)

| 证据分类 | 来源与校验状态 | 效力说明 |
| :--- | :--- | :--- |
| **真实源码事实 (Actual Source)** | 冻结 T051 Rust 源码（8 个文件）、Ducat 源码及 T009 报告均通过 SHA256 逐字节验证 | 确证离线报价引擎采用名义串联，无 `balanceOf`；Ducat 具有税收和免税规则定义 |
| **合成仿真事实 (Synthetic Model)** | 注入式有界整型代币守恒模型矩阵及 11 项单元测试 | 确证零税率守恒（差值 0）及正名义/负现金反例（差值 40,851 单元） |
| **运行期当前状态 (Runtime Status)** | 无 RPC/链上调用/节点二进制绑定 | 当前分支生效税率、免税名单命中情况及我方实际 EV 均记为 **UNKNOWN** |

---

## 6. 综合裁决 (Dynamic Verdict)

`EVAL_VALIDATED`: 零税率下名义与现金差值为 0（完全守恒）；在 300 bps 跨腿中间税率与 100 bps 最终提现税率下，名义毛利为 +29,000 单元，而模型实际现金收益为 -11,851 单元，现金损耗差值为 40,851 单元，证明名义报价与真实同币种现金留存存在实质性差异。
Quoting 控制路径定性为 `CONTROL_PATH_UNBOUND_NOMINAL_ONLY`（无成交绑定离线计算），不标记为引擎 BUG。
