# T068 报价腿间转账税与代币现金守恒语义审查

## 1. 冻结 Rust 源码与本地引用审计 (Frozen T051 & Own Sources)

针对冻结归档 `T051_build_inputs/source_snapshot.tar` 及基线目录 `T051_cratecheck/fixtures/baseline` 的核心 Rust 文件进行了逐字节 SHA256 与词法/子串扫描（Substring/Lexical Scan，非 AST 语法树解析）：

| 源码文件路径 | 字节大小 | 代码行数 | SHA256 哈希值 | 报价跨腿语义结论 |
| :--- | :--- | :--- | :--- | :--- |
| `rh_tri/src/quote.rs` | 3,734 | 131 | `cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93` | 仅串联名义输出，无接收余额检查 |
| `rh_quote/src/leg_quote.rs` | 10,100 | 341 | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | 仅单腿 AMM 数学名义输出，无转账税扣除 |
| `rh_quote/src/prescreen.rs` | 32,817 | 1,027 | `009a0a1563336cd731dabca9b8e2bfb71185e3ca0ce87ce6f03bf25c6aed4cdf` | 预筛在 USD 域事后折算税费扣减，非整型现金守恒 |
| `rh_core/src/types.rs` | 13,380 | 422 | `e947d2fe4774751c087122b5a3cc076ab6702e2c1ebece369af90fee741f3dd0` | 池与代币结构未包含转账税/FOT 字段 |
| `rh_quote/src/two_leg.rs` | 10,279 | 363 | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` | 两腿直接串联 `leg1.amount_out`，毛利为名义差值 |
| `rh_quote/src/types.rs` | 16,967 | 602 | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | 仅记录 `leg1_out`/`leg2_out` 名义整型值 |
| `rh_quote/src/tick_window.rs` | 3,385 | 102 | `5a5410a513235976073b06c953b46d7e86e3df9edd239b2717d73085d007c8d9` | 窗口状态不含余额差异追溯 |
| `rh_quote/src/unsupported.rs` | 2,334 | 75 | `6cb31a969428edf978d9bdef39b9d0f5e6b618a0efe1616cb3f0a387bed503a5` | 仅变体准入策略分支过滤（见核验注记） |

> [!NOTE]
> **关于 `rh_quote/src/unsupported.rs` 的哈希核验注记**：部分历史文档曾引用 2,043 字节 / 70 行变体版本。经本次直接对磁盘基线及快照压缩包进行逐字节 SHA256 检验，确证当前冻结基准文件大小为 2,334 字节、代码共 75 行，哈希为 `6cb31a969428edf978d9bdef39b9d0f5e6b618a0efe1616cb3f0a387bed503a5`。
> 本次静态审查采用**词法与子串扫描（Substring/Lexical Scan）**，并非全语法树 AST 解析。受检文件中的词法缺失（Lexical Absence）仅证明受检文件中无相关调用，不构成整程序全局无余额检查的数学证明。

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
1. **机制定性区分**：
   - Ducat hook 费用（通过 `beforeSwap`/`afterSwap` delta 调整费率）本质为 **Uniswap v4 池钩子费（Pool Hook Fee）机制**，在形式和扣除语义上**并不自动等同于标准 ERC20 FOT 转账税（Fee-on-Transfer Tax）**。
2. **税收规则与方向**：
   - 买入单（quote 入，DUCAT 出）：在 `beforeSwap` 按输入 quote 征收 `buyTaxBps`。
   - 卖出单（DUCAT 入，quote 出）：在 `afterSwap` 按输出 quote 征收 `sellTaxBps`。
   - 税收结算资产永远为另一侧资产（the other currency），从不对 DUCAT 征税。
3. **税率上限与免税角色**：
   - 治理上限：`MAX_TAX_BPS = 700`（7.0%）。
   - 免税映射：`taxExempt` 映射以 PoolManager 的 unlock 调用者 `sender` 为键。
4. **事实边界定性**：
   源码中存在的条件仅构成**条件性源码事实（Conditional Source Fact）**。在缺乏实时 RPC/EVM 存储快照的情况下，当前分支账户是否在免税列表中、链上实际生效税率数值均判定为 **UNKNOWN**，不构成实际税率或当前生效证明。

---

## 3. 注入式有界整型代币现金守恒模型 (Bounded Integer Model)

为了严谨评估名义报价与实际现金收益之间的差异，构建了分离各阶段转账税的有界整型标量模型（Scalar Bounded Integer Model）：
- **模型定位说明**：本模型基于有界单位比例（Bounded Unit Ratios）进行离线数值推演，**并非对 Rust 底层 AMM 浮点/定点算法的逐字数学证明（Not verbatim Rust/math proof of actual AMM）**；
- **严格类型约束**：金额与税率基点仅接受严格非负整数（Strict Ints），严格拒绝 `bool`（如 `True`）、`float`（如 `1.5`）及负数比例；
- **代币环路封闭性（Token Ring Closure）**：强制要求代币必须使用 20 字节标准 16 进制地址（`0x[0-9a-fA-F]{40}`），且环路必须封闭（`cycle_tokens[0] == cycle_tokens[-1]`），违者显式拒绝；
- **配置缺失即 UNKNOWN**：代币税率配置表中缺失的代币**绝不默认假设为 0**，而是精准传播为 `UNKNOWN_TAX_PROPAGATION`；
- **独立账本保留（Raw Tax Ledger）**：按代币地址分别记录各币种扣除的整型税费，**严禁将不同币种的税费直接累加**为无经济意义的单一代币标量 `total_tax_paid`；
- **物理边明确性（Distinct Actual Edges & No Double Counting）**：
  - 直连池到池中转（`direct_interleg=True`）在物理上仅存在 1 次代币转账，因此**严禁同时配置 `amm_output_tax_bps` 与 `inter_leg_tax_bps`**；若同时配置则直接抛错拦截（拒绝冲突/重复配置）；
  - 路由中转（`direct_interleg=False`）存在 2 次独立物理转账（池 -> 路由，路由 -> 下一池），分别计算两次转账税；
- **无盈利外推**：严禁包含 `$/h` 或 `currentprofit` 估算，所有反例仅代表模型仿真结果，而非实盘观测利润（Modeled only, not observed real profit）。

### 仿真实验矩阵数值计算结果 (Standalone Code Output)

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
   - 注入中间代币跨腿税率 300 bps（3.0%），最终提现税率 100 bps（1.0%）；
   - 跨腿实际入池代币：$1,050,000 - \lfloor 1,050,000 \times 300 \div 10000 \rfloor = 1,050,000 - 31,500 = 1,018,500$ 单元；
   - 第二腿池内兑换产出：$1,018,500 \times 98 \div 100 = 998,130$ 单元；
   - 最终交付提现扣税：$998,130 - \lfloor 998,130 \times 100 \div 10000 \rfloor = 998,130 - 9,981 = 988,149$ 单元；
   - **实际收到现金：988,149 单元，实际现金净利：-11,851 单元（实质亏损 -1.1851%）**；
   - **现金损耗差值：40,851 单元（名义 +29,000 减去现金 -11,851 = 40,851）**；
   - （注：此数据仅为模型计算反例，非实盘可捕获套利收益）。

3. **直连中转与路由双跳中转差异（Direct vs Router Standalone Output）**：
   - 输入：1,000,000 单元，中间腿税率 200 bps（2.0%）；
   - **直连单跳实际到账现金**：$1,008,420$ 单元；
   - **路由双跳实际到账现金**：$988,251$ 单元；
   - **双跳损耗差异差值**：$20,169$ 单元（$1,008,420 - 988,251 = 20,169$）；
   - 数值由独立代码实际运行生成，杜绝手工笔误。

4. **地址无别名独立性与原生代币账本（No Address Alias & Per-Token Ledger）**：
   - 代币 A（`0xaaaa...`）与代币 B（`0xbbbb...`）基于 20 字节十六进制地址严格隔离；
   - 代币 B 税率设为 400 bps 时，到账现金由 1,029,000 降至 987,840 单元（差值 41,160 单元）；
   - 代币 A 税率保持 0 bps 独立无污染；
   - 原生代币税费账本按代币分别记录：`raw_tax_ledger[BaseA]` 与 `raw_tax_ledger[InterB]`，杜绝跨币种求和。

5. **未知税率传播（UNKNOWN Propagation）**：
   - 当中间代币税率置为 `None`（UNKNOWN）或映射表中缺少配置时，状态精准传播为 `UNKNOWN_TAX_PROPAGATION`，未决参数标记为对应代币或变量名，严禁假设为 0。

---

## 4. 判据退化检查与隔离 (Degeneracy Reporting)

在仿真矩阵中自检并隔离退化案例，防止污染汇总裁决：
- **退化案例 1**：`amount_in = 0`，标定为 `DEGENERATE`，原因：输入金额必须大于 0；
- **退化案例 2**：兑换分母 `den = 0`，标定为 `DEGENERATE`，原因：兑换分母必须大于 0；
- **退化案例 3**：兑换比例列表为空 `leg_nominal_ratios = []`，标定为 `DEGENERATE`，原因：环路必须包含至少一腿兑换（防止 `UnboundLocalError`）；
- 退化案例共计 3 组，均已成功识别并排除出总裁决。

---

## 5. 证据分类与操作边界 (Evidence Taxonomy & Boundaries)

| 证据分类 | 来源与校验状态 | 效力说明 |
| :--- | :--- | :--- |
| **真实源码事实 (Actual Source)** | 冻结 T051 Rust 源码（8 个文件，包括核验的 unsupported.rs 2334 字节/75 行）、Ducat 源码及 T009 报告均通过 SHA256 逐字节验证 | 确证离线报价引擎采用名义串联，无 `balanceOf`；Ducat 具有池钩子费及免税规则定义 |
| **合成仿真事实 (Synthetic Model)** | 注入式有界整型代币守恒模型矩阵及 16 项单元测试 | 确证零税率守恒（差值 0）、直连与路由差异（差值 20,169 单元）及正名义/负现金反例（差值 40,851 单元） |
| **运行期当前状态 (Runtime Status)** | 无 RPC/链上调用/节点二进制绑定 | 当前分支生效税率、免税名单命中情况及我方实际 EV 均记为 **UNKNOWN** |

---

## 6. 综合裁决 (Dynamic Verdict)

`EVAL_VALIDATED`: 零税率下名义与现金差值为 0（完全守恒）；在 300 bps 跨腿中间税率与 100 bps 最终提现税率下，名义毛利为 +29000 单元，而模型实际现金收益为 -11851 单元，现金损耗差值为 40851 单元，证明名义报价与真实同币种现金留存存在实质性差异。
Quoting 控制路径定性为 `CONTROL_PATH_UNBOUND_NOMINAL_ONLY`（无成交绑定离线计算），不标记为引擎 BUG。

二级验收范围：上述税模型是注入单位比例与假设转账边的有界数学，不是Rust AMM逐字复刻、真实执行路径或本窗实际税。纯字符串扫描只描述所读文件，不能认证全程序无收款余额检查。标量边界参数没有已证真实路由绑定；只将严格闭环token-map的各币原始tax ledger按币种展示，不跨币加总。Ducat是hook增减/条件池费机制，不能套成全部ERC20转账税。单文件hash吻合不认证当前或历史运行binary。
