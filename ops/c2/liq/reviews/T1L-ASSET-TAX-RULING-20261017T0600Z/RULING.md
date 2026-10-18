# (a) 代币零税静态证明 —— 一级裁决：范围、判据、白名单

> 一级 T1L，2026-10-17T06:00Z。配合 `../T1L-SENDER-T595-A-REVIEW-20261017T0530Z/REVIEW.md` 与 `CHANGE-SPEC-B.md`。
> 本文确定**首轮的代币与池白名单**，以及我将据以判定 `PROVEN_ZERO_TAX` 的**判据**。
> 逐代币的最终 PASS/FAIL 在 §5，待字节码提取原件到齐后填入；**在 §5 填满之前本裁决不构成任何放行**。

---

## 1. 为什么 (a) 不需要改代码

`src/record_inputs.py:129-154` 的 `_qualify_sender_asset_registry` 已经是一个按代币的零税闸，且已在生产路径上（`qualify_route` 与 `derive_intent` 都调它）。它要求 `inputs['qualification']['tokens']` 每行 `state == "PROVEN_ZERO_TAX"`，且其引用的每份原件逐字段满足：

| 字段 | 必须等于 |
|---|---|
| `schema` | `rh-asset-tax-proof/v1` |
| `chain_id` | `4663` |
| `token` | 该代币地址（小写） |
| `state` | `PROVEN_ZERO_TAX` |
| `origin` | `primary` |
| `evidence_kind` | `asset_tax_gate` |

此外：路线每条腿的 `token_in`/`token_out` 都必须在 admitted 集合内，否则 `ROUTE_TAX_PROOF_MISSING`；`qualification['approved_v3_pools']` 必须与 `config.approved_v3_pools` **完全相等**，且每条腿的池都在其中，否则 `ROUTE_POOL_QUALIFICATION_MISMATCH`。

**结论：(a) 是补原件 + 收窄白名单，零代码改动。** 这也意味着 (a) 的风险面比 (b) 小得多，可以先落地。

---

## 2. 首轮代币白名单（3 个）

依据：2026-10-16T21:09Z–2026-10-17T00:45Z 影子 run `20261016T210926Z` 的 31 条 would-send，逐条用 `universe.json` 反查池与代币（样本池原件 `ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/would-send-events-31.jsonl`，SHA256 `836391bcec92ec3bf061e6324093f118b6947f396ee05736ebd6ef94bbf92cbe`）。

| 代币 | 出现在 31 条中 | T423 税表状态 |
|---|---|---|
| `0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73`（RH WETH） | 31 | `ZERO_TAX_OBSERVED`, `exact_tax_bps=0` |
| `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | 22 | `ZERO_TAX_OBSERVED`, `exact_tax_bps=0` |
| `0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18` | 13 | `ZERO_TAX_OBSERVED`, `exact_tax_bps=0` |

T423 的 `proofscope` 是 `TRANSFER_SCREEN`，是筛查不是生产证明 —— 这正是 §4 判据要补上的那一层。

## 3. 首轮池白名单（11 个，全 V3）

把 31 条路线限制为"代币 ⊆ §2 三个"**且所有腿 kind=V3**后，得到 **9 条路线、11 个池**。
（原先按代币筛出 12 条，其中 **3 条含一条 V2 腿**被我剔除 —— 池 `0x4c84F2CF264D561B8441C14Ec2306e1bCeA6cfba` 的 `kind` 是 `V2`、无 `fee_pips`/`tick_spacing`。授权原文规定首轮仅纯 V3、所有腿 venue=3，含 V2 候选须由解码器 fail-closed 拒绝且不计发送次数，故不得进白名单。）

`approved_v3_pools`（**必须与 `config.approved_v3_pools` 逐项相等，顺序不限，不得多也不得少**）：

| 池 | fee_pips | tick_spacing | code_hash |
|---|---|---|---|
| `0x0759985D218520B758d257D17C8b1e8050adf42C` | 150 | 200 | `0x880456b9b38fe0743ca5fb71155ff5ebb28dd0a65baf05e4dcd109dc217dccef` |
| `0x153cd4CDAAa208C30cFFa65A8ca168c72eA3f4df` | 2540 | 200 | `0x880456b9b38fe0743ca5fb71155ff5ebb28dd0a65baf05e4dcd109dc217dccef` |
| `0x16679e2ac1A798865eCf1c1639e67693ddB1C220` | 77 | 10 | `0xda57657ec68ddfb0987ba1352a44cefe40433e55585f3e4555b8ced4bbeb540d` |
| `0x52e65B17fB6E5BA00Ed806f37Afcd2DaA50271Ca` | 100 | 1 | `0x3298b5dd4e6f115074c526a55ad05a36fd73a0034ac22ec6cbaab32cc9c1e8d2` |
| `0x61e1210D8826d9B83702A5C833BBB541eB67B9D6` | 2000 | 40 | `0xede1f83eeb5ebee03f939ef0904b18aff60632c90d887e68455024b306460315` |
| `0x647bfD55CC873F3a4165064CF423D505D95289CD` | 2000 | 1 | `0x700cee14f1e53ea97cd5fc495e2525777425faa027c36323295225b0f371c76e` |
| `0x8C6A1726427e088575D39d6f0e2Ff6bD892b3FEa` | 2000 | 10 | `0xda57657ec68ddfb0987ba1352a44cefe40433e55585f3e4555b8ced4bbeb540d` |
| `0xC2eD0B7255182D216da1904DCA43919a14A80bDe` | 500 | 10 | `0xaa5184689e100c1542de609e8d9bd65fe1de69d9ccc542b67cb613b5ea43dfc6` |
| `0xc4a21f9d6485FC5893DD4A491B320a83DAF4Da1D` | 10000 | 200 | `0x835e0c486fda16ef0986fc4ea64080580cbadc8fefed60d9a1c8db62c5c905bb` |
| `0xD78480CAFEf722D75519e13B9f516e5704D0D659` | 3000 | 60 | `0x6f5d42ffbd440bd958c2f00b7e6c453e4d00af4aa097b2f470da3733a81bbcb0` |
| `0xF4D0171f995D576b972Aa982080eAf4dA456Cf9e` | 50 | 10 | `0xb8d2e89a3cbe0ba9660e19c12dd8f43a26570d6e62e235309805013fb5f415c1` |

这 11 个池涉及的代币恰好是 §2 的 3 个，无外溢。

**首轮机会量（这 9 条，3 小时 36 分窗口内）**：净利 min `1.744e13`、中位 `7.059e13`、max `4.813e15`、合计 `5.313e15` wei。约 2.5 条/小时 → 20 笔的次数上限大约对应 8 小时影子，不会一开跑就打满。

---

## 4. 我判定 `PROVEN_ZERO_TAX` 的判据

对 §2 每个代币，必须同时满足 A–E。**任何一项做不到就是 FAIL，不许用"观测到零税"顶替。**

**A. 代码身份锚定。** 在一个固定查询块 N（带 N 的十进制、十六进制与 block hash）取 `eth_getCode`，记录 runtime 字节长度、`sha256` 与 `keccak256`。原件必须含该次 JSON-RPC 的逐字请求与响应。

**B. 代理闭包完整。** 读 EIP-1967 实现槽 `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc`；另须记录 OZ legacy 槽 `0x7050c9e0…` 与 EIP-1822 槽 `0xc5f16f0f…` 的值（零或非零）。槽非零则对实现地址递归重做 A、B，直到实现槽为零。**三个槽全零才可判 DIRECT。** 槽全零不等于没有别的代理方式 —— 若在 D 的反汇编里出现 `DELEGATECALL`，则必须把其目标解析清楚，否则 FAIL。

**C. 选择器齐备。** 分发表里必须有 `0xa9059cbb`(transfer)、`0x23b872dd`(transferFrom)、`0x70a08231`(balanceOf)、`0x18160ddd`(totalSupply)。缺 transfer/transferFrom 的合约不是我们以为的 ERC-20，FAIL。

**D. transfer / transferFrom 可达切片无扣费证据。** 从各自入口做静态可达性收集，逐条满足：
1. 切片内**没有任何对转账金额做缩减的算术**：不得出现 `MUL`/`DIV`/`MOD`/`EXP` 作用在转账金额上；`SUB` 只允许出现在"余额 − 金额"与"授权额 − 金额"这类**恒等守恒**的位置，且必须能指出对应的 `SSTORE` 槽。
2. 切片内每个 `SSTORE` 都能归因到：发送方余额、接收方余额、授权额（transferFrom）这三类之一。**出现无法归因的 `SSTORE` 即 FAIL**（那是费用累计、黑名单标记或重基计数的典型位置）。
3. 切片内不得出现 `CALL`/`DELEGACALL`/`STATICCALL` 到非白名单地址（即不得有转账钩子、路由回调、费用分发）。出现即 FAIL。
4. 切片内 `LOG*` 必须只有标准 `Transfer`（topic0 = `keccak("Transfer(address,address,uint256)")`）与 transferFrom 的 `Approval`。多出来的事件要能解释，否则 FAIL。
5. **`UNRESOLVED_JUMP` 数量必须为 0。** 有一个解析不出的跳转，就等于有一段我没看过的代码，一律 FAIL —— 不接受"覆盖率 95% 应该没问题"。

**E. 费率常量扫描。** 切片内 1..100000 范围的 `PUSH` 常量全部列出。出现 100 / 250 / 300 / 500 / 1000 / 10000 这类典型 bps 值且无法解释其用途的，FAIL。

**另外三条程序性要求：**
- 原件必须由非我本人产出（本轮由 agy/gemini 做机械提取），我只做判定；提取脚本与其输出一并入证，且**反汇编必须可复现**（重跑一次字节一致）。
- 代币代码在首轮期间可能变。`sim_assert.prepare`（见 CHANGE-SPEC-B §3.1）每笔签前都会用 `eth_getCode` 的 keccak 与本裁决登记的 `runtime_keccak256` 比对，不符即拒。**所以本裁决的有效性绑定在代码哈希上，不绑定时间。**
- 11 个池的 `code_hash` 同样由 `sim_assert.prepare` 每笔核对，与本裁决 §3 表格登记值不符即拒。

---

## 5. 逐代币判定

**状态：待原件。** 机械提取已派给 agy（gemini-3.8-flash high，spec `SPEC-T1L-TOKEN-CODE-EXTRACT.md`，工作树 `wt-liq-t1l-inventory-20261017T0500Z`），交付物为 `t1l-token-code-20261017/REPORT.md` 及逐地址原件。

| 代币 | A 身份 | B 代理闭包 | C 选择器 | D 切片 | E 常量 | 判定 |
|---|---|---|---|---|---|---|
| `0x0Bd7D308…`（WETH） | 待 | 待 | 待 | 待 | 待 | **PENDING** |
| `0x5fc5360D…` | 待 | 待 | 待 | 待 | 待 | **PENDING** |
| `0x2E8c3116…` | 待 | 待 | 待 | 待 | 待 | **PENDING** |

已知旁证（来自 `LIMITATIONS-T595.md`，**不作为本裁决证据，仅供交叉核对**）：WETH `0x0bd7d308…` 是代理，runtime 2202 B，实现 `0xc6b81b429797e0f555440b70cd99e032d7ae947e`，实现代码 6961 B；`0x5fc5360d…` 是代理，runtime 170 B，实现 `0x68184c449e1a8f34fa18d289737129fd27b66f8f`，代码 18644 B。第三个代币 `0x2E8c3116…` 此前没有定位过代码证据，是本轮的新工作量。

**§5 填满且三行全 PASS 之前，不得生成任何 `rh-asset-tax-proof/v1` 原件，不得把 `state` 写成 `PROVEN_ZERO_TAX`。**

---

## 6. 与授权原文的关系

现行 `USER-AUTH-FINAL.txt`（SHA `7d241507a03179e2…`）第 5 条把放行绑定在"逐候选 FULL_SWAP_BALANCE_ATTRIBUTION 证据包"的终审上，而该闸已被 A 审判定不可满足。换成 (a)+(b) 需要用户本人在 t2-liq 贴一段新的授权原文，其中至少要覆盖：

1. 把生产税闸的判据由"逐候选全额余额归因证据包"改为 (a) 按代币静态零税证明 + (b) 逐候选 `eth_simulateV1` 真实断言，两者**并列必过**；
2. 首轮代币白名单 = §2 的 3 个，池白名单 = §3 的 11 个，仅纯 V3，不得在本轮内扩充；
3. 明确 `eth_simulateV1` 断言只排除"报价本身是假的"，**不保证**下一个块仍能成交 —— 竞争失败由 `min_profit` 地板与 status0 熔断承担；
4. 其余资金闸、次数帽、日/累计 gas 帽、余额底线、熔断、扩展账本记账规则、`rh_official` 单路由、回执 ≥15 确认等**全部沿用不变**。

**这段原文不由我起草**（一级不代写资金授权文字）。c2（codex）已无额度，建议由 agy 按本裁决与 CHANGE-SPEC-B 起草，我逐 SHA 审后交用户贴出。

---

# 修订 1 —— 2026-10-17T05:40Z：第一轮机械提取判 FAIL，判据 D 改为差分模拟

机械提取第一轮已交付（agy，工作树 `wt-liq-t1l-inventory-20261017T0500Z/t1l-token-code-20261017/`，锚定块 N=90681149 / `0x567af3d`，hash `0x8482c3408786fc7f6e42847776b04bb7e14fae56512f67a1710c0d3cea797074`）。原件齐全可用，但**逐代币判定全部 FAIL**。原文 §4 的判据 D 同时被我判定为方法性错误，本修订取代它。

## 修订 1.1 逐代币判定（取代 §5 的 PENDING）

| 代币 | A 身份 | B 代理闭包 | C 选择器 | D 切片 | E 常量 | 判定 |
|---|---|---|---|---|---|---|
| `0x0Bd7D308…` → 实现 `0xc6b81b429797e0f555440b70cd99e032d7ae947e` | PASS | PASS | PASS | **FAIL** | 无异常 | **FAIL** |
| `0x5fc5360D…` → 实现 `0x68184c449e1a8f34fa18d289737129fd27b66f8f` | PASS | PASS | PASS | **FAIL** | 无异常 | **FAIL** |
| `0x2E8c3116…` | PASS | **FAIL** | 不适用 | **FAIL** | 不适用 | **FAIL** |

身份已可用（这部分留作后续原件）：

| 地址 | runtime 字节 | keccak256 |
|---|---|---|
| `0x0bd7d308…`（代理） | 2202 | `0x5706be52f64875fee65a2cec0d80e47a23d8793cbe85d214b48445e2d05f5353` |
| `0xc6b81b42…`（实现） | 6961 | `0xbe1295f37be34ffe03ad779bda0ef278907e1856b51a3be2f35ee541d75d4650` |
| `0x5fc5360d…`（代理） | 170 | `0x864cc9ad53b338b82da1f7cab85ab0b3d5c8861acb422b6fec63cf36234f36a6` |
| `0x68184c44…`（实现） | 18644 | `0x3a551ac5c744af57e68a1d1431ac403c0f516ffd7d224a75746aee11fc4f3baf` |
| `0x2e8c3116…`（EIP-1167 最小代理） | 44 | `0xf10f86b05965a827a332e6c73086f18026fbe3917f4bffbec3f938b3b5397b56` |

## 修订 1.2 `0x2E8c3116…` 的代理被漏掉了（B FAIL）

提取方把它判成 `DIRECT`，理由是 EIP-1967 / OZ legacy / EIP-1822 三个槽都是零。但它的 44 字节 runtime 是教科书式的 **EIP-1167 最小代理**：

```
0x3d3d3d3d363d3d37363d73 3be8b97fd0e713b5abe0649fa830223b6b4bc599 5af43d3d93803e602a57fd5bf3
```

反汇编里 `PUSH20 0x3be8b97fd0e713b5abe0649fa830223b6b4bc599` 紧接 `DELEGATECALL`（我已自行复核该 44 字节与反汇编）。**真正的 ERC-20 实现是 `0x3be8b97fd0e713b5abe0649fa830223b6b4bc599`，而它从头到尾没有被取过代码、没有被分析过。**

这正是 §4 判据 B 里写明的情形："槽全零不等于没有别的代理方式 —— 若在反汇编里出现 `DELEGATECALL`，则必须把其目标解析清楚，否则 FAIL"。判 FAIL。

**判据 B 据此加严**：代理种类不得只看那三个存储槽。runtime 反汇编中出现的任何 `DELEGATECALL`，其目标必须被静态解析出来（字面量 `PUSH20` 即为解析成功）并纳入闭包与代码哈希钉死集合；目标无法静态解析的，该代币直接 FAIL。EIP-1167 必须作为独立的 `proxy_kind` 记录，不得归入 `DIRECT`。

## 修订 1.3 判据 D 作废，改为差分转账模拟

原 D 要求从 `transfer` / `transferFrom` 入口做静态可达性收集，并要求 `UNRESOLVED_JUMP` 为 0。**这个方法对 solc 产物不可行，是我出判据时的错误。** 证据：

- 两个实现合约的 `transfer` 切片各只有 58 条指令、覆盖率 1.36% 与 0.52%，`transferFrom` 切片 59 条；
- 每个切片的 `SSTORE` 计数都是 **0** —— 转账函数不写任何存储是不可能的，这证明遍历从未进入函数体；
- 遍历都停在同一处：`0xc6b81b42` 的 `pc=5584`、`0x68184c44` 的 `pc=16200`。我核了 `slice-transfer.asm`，那里是 ABI 解码辅助函数的结尾，通过**栈上返回地址**跳回调用点。solc 的内部函数返回一律是栈上跳转，所以"遇到无法静态解析的跳转就停"的规则必然在第一个内部调用处终止。

要靠纯反汇编走完 solc 产物的控制流，需要栈感知的符号执行，不是本轮该做的工程量。

**新判据 D′（差分转账模拟，用真实节点输出直接测"零税"）**

对每个代币，在固定锚定块 N 上发**一次** `eth_simulateV1`，同一个 `blockStateCalls` 块内按序放入这些调用，**不使用任何 `stateOverrides` / `blockOverrides`**：

1. `balanceOf(H)` —— H 是在块 N 已持有该代币的地址（用首轮白名单里的池即可）
2. `balanceOf(R)` —— R 取我们的 owner EOA
3. `transfer(R, X)`，`from` = H
4. `balanceOf(H)`
5. `balanceOf(R)`

断言（全部从响应真实字段读）：调用 3 的 `status` 为成功；`balanceOf(H)` 减少量**恰好等于** X；`balanceOf(R)` 增加量**恰好等于** X；调用 3 的 `logs` 中由该代币发出的标准 `Transfer` 事件恰好一条且 `value` 等于 X。

X 必须取至少三档：`1`、`10**12`、以及不超过 H 在块 N 余额一半的一个大额值；**三档全部精确相等才算通过**（按百分比抽税的代币在 X=1 时可能因取整看不出来，大额档才暴露；固定额抽税则在小额档暴露）。

对 `transferFrom` 同样做一遍：先 `allowance(H, R)`，再以 `from`=R 调 `transferFrom(H, R, X)`；若 allowance 为 0 则该档记为 `ALLOWANCE_UNAVAILABLE`，**不得用 `stateOverrides` 伪造授权额**，改为仅以 `transfer` 档位结论为准并在原件中如实标注。

静态部分降级为**辅助扫描**，不再是判定项：仍要产出完整反汇编、选择器分发表、以及全合约（不只切片）范围内 `DELEGATECALL` 的出现位置与目标。若全合约扫描发现 `transfer`/`transferFrom` 选择器对应的分发目标不存在，该代币 FAIL。

**D′ 相对 D 是更强而非更弱的证据**：它直接测量"转 X 是否恰好到账 X"，用的是节点真实返回的余额数字，而不是我对字节码的推断。

## 修订 1.4 本修订对后续的影响

- §4 的 A、B（含修订 1.2 的加严）、C、E 继续有效；D 作废，改为 D′。
- §5 的三行判定现为 **FAIL**，必须按 D′ 重跑后重新判定。
- 代码哈希钉死集合增加 `0x3be8b97fd0e713b5abe0649fa830223b6b4bc599`（待取 runtime 后补 keccak256）。首轮需钉死的地址因此是：3 个代币 + 3 个实现 + 11 个池 = 17 个。
- §6 对授权原文的要求随之修改：(a) 的判据表述应为"按代币的差分转账模拟零税证明 + 代码身份与代理闭包钉死"，不再提静态可达切片。**原文起草据此重做。**


---

# 修订 2 —— 2026-10-18T06:10Z：五个代币按 D′ 全部 PASS；首轮白名单改为 5 代币 / 27 池

## 修订 2.1 判定（取代修订 1.1）

D′ 差分转账模拟原件：`ops/c2/liq/t1l-tax-sim-evidence-20261018/`（第一轮 `t1l-tax-sim-20261017/`，第二轮 `t1l-tax-sim-2-20261018/`；ART `438c916c0`、`eb8243c68`）。锚定块 N = 90681149 / `0x567af3d`，hash `0x8482c3408786fc7f6e42847776b04bb7e14fae56512f67a1710c0d3cea797074`。**每一条 Δ 都由一级从原始响应重算，不采信交付报告里的数字。**

| 代币 | 代理 | 真实实现 | runtime keccak256（钉死值） | D′ 三档 | 判定 |
|---|---|---|---|---|---|
| `0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73` | EIP-1967 | `0xc6b81b429797e0f555440b70cd99e032d7ae947e` | 代理 `0x5706be52…`，实现 `0xbe1295f3…` | 3/3 精确 | **PASS** |
| `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | EIP-1967 | `0x68184c449e1a8f34fa18d289737129fd27b66f8f` | 代理 `0x864cc9ad…`，实现 `0x3a551ac5…` | 3/3 精确 | **PASS** |
| `0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18` | EIP-1167 | `0x3be8b97fd0e713b5abe0649fa830223b6b4bc599` | 代理 `0xf10f86b0…`，实现 `0x67a382a6…` | 3/3 精确 | **PASS** |
| `0x813D909Bec3d16C10a6e1E5e0a6725C332F735ba` | 直接 | — | `0x8c3767825af83d944bb61a91f760997fa6c12dc4bd3f9f46f3f4007be0440669` | 3/3 精确 | **PASS** |
| `0x39dBED3a2bd333467115dE45665cC57F813C4571` | 直接 | — | `0x16c3d3ede897688ddff79262606f13bead398332e65001f192460fbac4e1fb85` | 3/3 精确 | **PASS** |

逐项依据：
- **A 身份**：五个代币 + 三个实现均有块 N 的 `eth_getCode` 逐字请求/响应、长度、sha256、keccak256。keccak 实现用链上已知池 `code_hash` 交叉验证（`0x0275eD9A…` 的 universe `code_hash` 与 `keccak(eth_getCode)` 一致，前缀 `0xfc9cab7472b5d4dc`），空串测试向量正确。
- **B 代理闭包**（含修订 1.2 的加严）：三个代理各解析到唯一实现；三个实现与两个直接合约的三个代理槽均为零且**全合约 `DELEGATECALL` 计数为 0**，闭包到此封口。
- **C 选择器**：五个最终实现均含 `transfer`/`transferFrom`/`balanceOf`/`totalSupply` 分发项。
- **D′ 差分模拟**：15 次 `eth_simulateV1`（5 代币 × X∈{1, 1e12, 持币方余额/2}），每次：`status=0x1`、持币方减少量 = 接收方增加量 = X、该代币发出的标准 `Transfer` 日志恰好一条且 `value=X`、`from/to` 与调用一致；请求均锚定 `"0x567af3d"`、无 override、响应 `parentHash` = 锚点哈希、`number` = 锚点+1。15/15 精确。
- **E 常量**：全合约扫描无需解释的费率型常量（辅助项，不作判定）。
- `transferFrom` 档五个代币均 `ALLOWANCE_UNAVAILABLE`（持币方对 R 授权为 0），**未伪造授权额**；按修订 1.3 以 `transfer` 档结论为准并如实标注。`transferFrom` 路径与 `transfer` 共用同一余额更新实现，这一点由选择器分发到同一实现合约且无其它 DELEGATECALL 支撑，但**不是**对 `transferFrom` 的直接测量，写入风险项。

## 修订 2.2 首轮白名单 v2（取代 §2/§3）

数据源：24 小时影子 run `20261017T045044Z` 的 189 条 would-send（本地副本 `ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/would-send-events-24h.jsonl`，SHA256 前缀 `2945050822f817b0`）。筛选：所有腿 kind=V3 且路线代币 ⊆ 上表五个。

- **路线 39 条 / 24h**（2 腿 18、3 腿 9、4 腿 12），净利合计 `1.343e15` wei，中位 `1.79e13`，最大 `2.81e14`（无极端离群值），费用合计 `6.50e14`。
- **池 27 个，全部 V3**，涉及代币恰为上表五个。清单、`code_hash`、`fee_pips` 见 `ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/whitelist-v2-5tokens.json`（SHA256 前缀 `a9454a9d24533777`）。`approved_v3_pools` 必须与该文件逐项相等。
- 需钉死代码哈希的地址：5 代币 + 3 实现 + 27 池 = **35 个**。

## 修订 2.3 下一步

1. 生成 5 份 `rh-asset-tax-proof/v1` 原件（字段按 `record_inputs._qualify_sender_asset_registry` 要求：`schema`/`chain_id=4663`/`token`/`state=PROVEN_ZERO_TAX`/`origin=primary`/`evidence_kind=asset_tax_gate`，另附本裁决路径与 SHA、D′ 原件引用与 SHA、`runtime_keccak256`、实现地址）、`t566-v3-pool-registry/v1`（27 池）、`t579-arb-qualification/v1` 覆盖层（`tokens` 行引用上述原件，`approved_v3_pools` = 27 池，`author_id` ≠ `reviewer_id`，`review_verdict` 由一级审后填 ACCEPT）。由 agy 生成，一级逐 SHA 核。
2. 授权原文按 5 代币 / 27 池 / D′ 判据重新起草。
3. 送 Fable 挑刺。

## 修订 2.4 风险项（写给授权原文与终审记录）

- D′ 证明的是"在块 N 转 X 恰好到账 X"。代币代码若升级（代理换实现）证明即失效——由每笔签前 `eth_getCode` keccak 比对兜底，不符即拒。
- `transferFrom` 未直接测量（见 2.1）。
- 五个代币均为 TRANSFER_SCREEN 观测零税 + 本轮 D′ 精确；但本裁决**不**证明代币没有暂停/黑名单/所有者铸销等管理员权限——那类风险由单笔 gas 上限、日帽与 status0 熔断承担，不由税闸承担。

---

# 修订 3 —— 2026-10-18T06:46Z（一级 T1M）：两方向补测 + 新增 5 代币；白名单 v3 = 9 代币 / 43 池

决策背景：用户 10/18 选 B 路线（引擎口径 g31f + 白名单扩到前 10 代币）。前 10 = 24h run `20261017T045044Z` 189 条 would-send 按路线代币出现频次取前 10（一级从 `would-send-events-24h.jsonl` 重算，见 §3.1）。

## 修订 3.1 原件与复核方式

- 两方向（Fable S1）：`ops/c2/liq/t1l-tax-sim-evidence-20261018/t1l-tax-sim-3-20261018/`（旧 5 代币）；新 5 代币全套：`…/t1l-tax-sim-4-20261018/`（代码身份、三槽、反汇编、三档 D′、两方向）。spec 同目录 `SPEC-T1L-TAX-SIM-3-DIRECTIONS.md`、`SPEC-T1L-TAX-SIM-4.md`。执行者 agy gemini-3.8-flash high，两次均一次交付。
- **一级独立复核（不采信交付报告）**：逐个请求核结构（调用个数/顺序/from/to/calldata 逐字、锚 `"0x567af3d"`、无 override、`validation:false`）；逐个响应核 `parentHash` = 锚点哈希、`number` = 90681150；Δ、`status`、该代币发出的标准 Transfer 日志条数与 `from/to/value` 全部从原始 `returnData`/`logs` 重算；runtime keccak256 用独立实现（pycryptodome，空串向量通过）对 `eth_getCode` 原始响应重算；操作码扫描用一级自写的、跳过 PUSH 数据的线性扫描，而非 agy 的 `runtime.asm`。
- 两方向结构：同一 `eth_simulateV1` 内 `H→K transfer(X)`（方向 A，池→我方合约）、`K→H transfer(X)`（方向 B，我方合约→池），K = `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`，X = 1e12。

## 修订 3.2 判定（在修订 2.1 之上追加；旧 5 行判定不变，仅补两方向列）

| 代币 | 代理 | runtime 字节 / keccak256（钉死值） | D′ 三档 | 方向 A / B | 判定 |
|---|---|---|---|---|---|
| `0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73` | EIP-1967 | 同修订 2.1 | 3/3 | ✓ / ✓ | **PASS** |
| `0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168` | EIP-1967 | 同修订 2.1 | 3/3 | ✓ / ✓ | **PASS** |
| `0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18` | EIP-1167 | 同修订 2.1 | 3/3 | ✓ / ✓ | **PASS** |
| `0x813D909Bec3d16C10a6e1E5e0a6725C332F735ba` | 直接 | 同修订 2.1 | 3/3 | ✓ / ✓ | **PASS** |
| `0x39dBED3a2bd333467115dE45665cC57F813C4571` | 直接 | 同修订 2.1 | 3/3 | ✓ / ✓ | **PASS** |
| `0x15f3385625D7e364C5a6216FBbceadf10fa90e7d` | 直接 | 2112 B / `0xf8417e03f3c68b61da2f6266abe66d0e8aa48b4f28823f1dc96cca1a090dc2ae` | 3/3 | ✓ / ✓ | **PASS** |
| `0x020bfC650A365f8BB26819deAAbF3E21291018b4` | 直接 | 4830 B / `0x725781ccca82a0bf9b1f8920b2fe58ea1e4facf46d0db9f50226d6409de890fe` | 3/3 | ✓ / ✓ | **PASS**（见 3.3 注） |
| `0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31` | 直接 | 9593 B / `0x4af7ed8b3f55d191fc8d6c2b5b3ab41c5291c07cc02aab43b58cc10bd9fcf25d` | 3/3 | ✓ / ✓ | **PASS** |
| `0xAa07A0e9209e16aC99708C3EC70159c6eF3128A3` | 直接 | 3248 B / `0x67d7a9d1677c238d9dae8679f500586f7d189e7bcda59964f3ce634dcf7363cf` | 3/3 | ✓ / ✓ | **PASS** |
| `0xd0601CE157Db5bdC3162BbaC2a2C8aF5320D9EEC` | **Beacon 代理** | 283 B / `0x6c1fdd40002dcb440c7fff6a84171404d279ccb057803b65826f7546acd65630` | 3/3 | ✓ / ✓ | **FAIL**（见 3.3） |

计数：新 4 代币 D′ 12/12、两方向 8/8；旧 5 代币两方向 10/10；全部精确。四个新 PASS 代币：三个代理槽全零、全合约 DELEGATECALL 计数 0、`transfer`/`transferFrom`/`balanceOf`/`totalSupply` 选择器齐全、持币方 H 均为 universe 内 V3 池。

## 修订 3.3 两处一级裁定

**T10 `0xd0601CE1…` FAIL —— Beacon 代理，闭包不可钉死。** 283 字节 runtime：`PUSH32 0x…e10b6f6b275de231345c20d14ab812db62151b00` → `STATICCALL implementation()`（选择器 `0x5c60da1b`）→ 对返回地址 `DELEGATECALL`。三个标准槽全零。实现地址每笔由 beacon 动态给出：beacon 一换实现，代币自身字节码与三槽都不变，`sim_assert.prepare` 的 `eth_getCode` keccak 比对与 EIP-1967 槽比对**都发现不了**。按修订 1.2"DELEGATECALL 目标无法静态解析即 FAIL"判 FAIL。agy 交付把该目标记为 `null` 且未识别 beacon、未递归，记为执行器判断类缺陷（不影响测量原件本身）。若以后要纳入，需在 `prepare` 加 beacon `implementation()` 比对与实现代码 keccak 钉死，属 sender 改动，不在本轮。

**T7 `0x020bfC65…` PASS（附注）。** 全合约唯一外部调用是 `STATICCALL` 写死的工厂 `0x1f7d7550b1b028f7571e69a784071f0205fd2efa` 的 `getPool(self, WETH, 10000)`（选择器 `0x1698ee82`）——即代币会识别自己的 WETH/1% 池并可能对其另作处理。一级在块 N `eth_call` 该工厂得 `0xa70fc67c9f69da90b63a0e4c05d229954574e313`，**正是 D′ 三档与两方向使用的持币方 H**；对该池转出、转入合约、合约转回该池均精确。风险注记：若其特殊逻辑依赖时间或开关，块 N 的测量不覆盖未来状态，由 (b) 逐候选 `eth_simulateV1` 净利事件断言兜底。
另：T6 `0x15f33856…` 线性扫描见 1 个 `STATICCALL`（目标为地址 `0x01` 的 ecrecover 预编译，permit 签名）与 1 个 "CALL"（位于 `INVALID` 之后的常量区，是 Transfer topic0 常量字节被当作操作码，不可达），均不影响判定。

## 修订 3.4 首轮白名单 v3（取代修订 2.2）

- 文件：`ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/whitelist-v3-9tokens.json`，SHA256 `05d54c8cbc48b430054c30b65961c9dfcb03e4072dfb65b75b575b0fb5d8ec78`。
- 代币 9 个（上表 PASS 行）；筛选：所有腿 kind=V3 且路线代币 ⊆ 9 个；池 = 命中路线的池并集，**43 个，全部 V3**，所含代币恰为这 9 个，无外溢；v2 的 27 池全部包含在内。
- 24h 覆盖：79 条路线，净利合计 `6.213e15` wei（旧口径），中位 `1.857e13`。
- 按 g31f 口径（`--safety-margin-bps 6667 --min-profit-wei 1e13`）回放：16 条/24h 出候选；按 sender 地板最严口径（maxFee = 3×baseFee）**11 条/24h 过地板**（v2 五代币仅 3 条）。
- 需钉死代码哈希的地址：9 代币 + 3 实现 + 43 池 = **55 个**。
- 未纳入：T10（3.3）；第 11 名起不扩（首单优先，样本已够）。

## 修订 3.5 风险项（追加到修订 2.4）

- 两方向补测覆盖"池→我方合约""我方合约→池"，但 H 只是每个代币的一个池；对**其它池**单独收税的写法不在测量内（N5），由 (b) 逐候选净利事件断言兜底。
- T7 的池识别逻辑见 3.3。
- 修订 2.4 三条仍有效。
