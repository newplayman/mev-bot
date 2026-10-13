[DONE] PARTIAL — NRF 初轮交付已归档；原子可行性 UNKNOWN，待纯离线二轮验收
# NEVM 闪贷与零库存可行性（2026-10-13）

## 总览

| 链 | VERIFIED 闪贷源 / 费率 | 单笔借款→循环→还款可行占比 | 7日 Gas 浮存（5% / 15% 观察量）| 判定 |
|---|---|---:|---|---|
| Polygon 137 | Balancer V2 Vault 0；Aave V3 5 bps | UNKNOWN；代币候选上界 92.6% | 408.722 / 1,226.167 POL；$41.46 / $124.37 | UNKNOWN |
| PulseChain 369 | Balancer V2 Vault 0 | UNKNOWN；代币候选上界 85.8% | 5,950,629.543 / 17,851,888.628 PLS；$59.52 / $178.55 | UNKNOWN |
| Base 8453 | Balancer V2 Vault 0 | UNKNOWN；代币候选上界 96.4% | 0.3053 / 0.9158 ETH；$761.42 / $2,284.27 | UNKNOWN |
| Arc 5042 | 无候选源 VERIFIED | UNKNOWN；候选上界 0% | 4.4126 / 13.2379 USDC；$4.41 / $13.23 | UNKNOWN |
| HyperEVM 999 | 无候选源 VERIFIED | UNKNOWN；候选上界 0% | 0.1427 / 0.4282 HYPE；$12.23 / $36.69 | UNKNOWN |
| Monad 143 | 无候选源 VERIFIED；余额 RPC 遇 429 | UNKNOWN；候选上界 0% | 65.365 / 196.096 MON；$1.70 / $5.09 | UNKNOWN |

## 口径与限制

- 过滤 `suspect=true`、`lp_op=true`；Gas 均值取剩余循环 tx 的 `gas_native`；Base 合并三段窗口。日频=合格 tx/窗口秒×86,400。
- 浮存=均值 Gas×(观察日频×5%或15%)×(1+失败计数/合格循环数)×7。失败比严格按题定分母；计数可高于循环数，不能解释成独立交易失败概率。USD 用结果文件 `native_price_usd`。
- `pos` 只给净正流 token，不含循环起始顺序、所需本金、完整路径/回调或历史流动性。下列“候选上界”仅表示该 tx 的正流 token 在已验证借方地址有正 `balanceOf`；不是单笔可执行占比。严格原子可行占比六链皆 UNKNOWN。
- V2/V3 池只凭观察到的 `types` / `pools` 说明样本中存在该类池；没有逐池 token0/token1、fee tier、储备及历史深度。不能确定池是否借得出该 token 或是否在循环外，故 V2/V3-only 与 neither 的分拆为 UNKNOWN。

## 分链核实

### Polygon 137
- VERIFIED：Balancer Vault `0xBA12222222228d8Ba445958a75a0704d566BF2C8`；collector fee=0（返回原始值 0）；Aave Pool `0x794a61358D6845594F94dc1DB02A252b5b4814aD` premium=5/10,000=5 bps。Morpho 候选无代码，排除。
- Balancer top-token 非零原始余额：`0x0d500…1270`=756244320248594124698132；`0xe261…61db`=201336334805267377520；`0xc213…e8f`=34701312538；`0x8f3c…a063`=59034186970691978032231；Aave Pool 对 top token `0x0d500…1270`=3634256433837060634、`0xc213…e8f`=152564912、`0x8f3c…a063`=3340122709118236600（另两 token 为0）。精度未核验，金额不可换算。
- 样本池地址：V2 `0xeef611894ceae652979c9d0dae1deb597790c6ee`；V3-like `0xb6e57ed85c4c9dbfef2a68711e9d6f36c56e0fcb`。逐池回调/费率 UNVERIFIED（V2通用还款约30.09 bps仅为文档机制值，非此池核验）。
- 54 笔；借方 token 支持候选 50/54=92.6%；V2/V3-only 与 UNKNOWN 分项 UNKNOWN。平均 Gas 0.412236 POL；648.18 笔/日；失败 182/54=3.3704。
- 判定：UNKNOWN（未证明≥50%循环满足同交易借还；Gas 浮存两档均 <$200 不能替代路径/深度证据）。

### PulseChain 369
- VERIFIED：Balancer Vault 同上；fee=0。Morpho 候选无代码；Aave 地址未验证，均排除。Balancer top-token 正余额仅可按原始单位读：`0xa107…9a27`=93278545746737255017；`0x6b17…1d0f`=16626597191941580805599619；`0x2b59…eb39`=1。其余前五 token 为 0。
- 样本池地址：V2 `0xf5a89a6487d62df5308cdda89c566c5b5ef94c11`；Pancake V3-like `0x020dd2387736729135b95596071f612b793a8fbf`。逐池回调/费率 UNVERIFIED，token pair 与 fee tier UNKNOWN。
- 5,379 笔；借方 token 支持候选 4,615/5,379=85.8%；V2/V3-only 与 UNKNOWN 分项 UNKNOWN。平均 Gas 312.411344 PLS；21,525.97 笔/日；失败 8,220/5,379=1.5282。
- 判定：UNKNOWN（未证明原子兼容；5%/15% Gas 浮存 <$200，不能证明借款深度或路径）。

### Base 8453
- VERIFIED：Balancer Vault 同上；fee=0。Morpho 候选代码/视图不满足验证；Aave 候选未验证。Vault top-token 原始余额：USDC 地址 `0x8335…2913`=67718042317；WETH 地址 `0x4200…0006`=18075965991593433243；`0xcbb7…33bf`=2285754，`0xfde4…9bb2`=14332085；另一个 top token 为0。原始单位，精度未核验。
- 样本 V3-like 池 `0x2df380544b88adb3ad0a94100dcc45fd705aae2d`；逐池回调/费率 UNVERIFIED，token pair 与 fee tier UNKNOWN。
- 2,433 笔；借方 token 支持候选 2,346/2,433=96.4%；V2/V3-only 与 UNKNOWN 分项 UNKNOWN。平均 Gas 0.00001904 ETH；19,474.82 笔/日；失败 3,290/2,433=1.3522。
- 判定：UNKNOWN（Gas 浮存 $761.42–$2,284.27 已超 $200；且未证明原子兼容）。

### Arc 5042
- Balancer Vault 候选 `0xBA122…BF2C8` 返回空代码；Morpho 也无代码/有效视图；无 Aave 候选。均 UNVERIFIED 并排除。V2/V3 类池见样本，但池 token、外部借方和费率 UNKNOWN。
- 样本池：V3-like `0x82916bee18fcef517b26c72d7cb5f13694e1db41`；V2 `0x55935d324edf000aafe5d0b84771116dac702f21`。逐池闪借回调和费率 UNVERIFIED。
- 78 笔；无 VERIFIED 主借方，候选上界 0%；V2/V3-only 与 neither 分项 UNKNOWN。平均 Gas 0.040407 USDC；312.01 笔/日；失败 0/78。
- 判定：UNKNOWN（零本金条件未证明；现有证据也不能判定库存规模）。

### HyperEVM 999
- Balancer Vault 候选空代码；Morpho 候选无代码/有效视图；Aave 候选未验证。无 VERIFIED 闪贷源；样本中有 V2/V3 类池，但池 token、回调及 fee tier UNKNOWN。
- 样本池：V3-like `0xc22fad66665343d385608cc45d2e1484f9ba8d6b`；V2 `0x6c9408de11f3ad1388de1c4fe011520c757d93b5`。逐池闪借回调和费率 UNVERIFIED。
- 219 笔；无 VERIFIED 主借方，候选上界 0%；V2/V3-only 与 neither 分项 UNKNOWN。平均 Gas 0.00046552 HYPE；876.04 笔/日；失败 0/219。
- 判定：UNKNOWN（不能把观察到的 V2/V3 swap 推断为可借；库存需求规模无证据）。

### Monad 143
- Balancer Vault 候选空代码；Morpho 无代码/有效视图；Aave 候选未验证。首个 token `balanceOf` 请求收到 HTTP 429，依规则停止 Monad 后续 RPC。无 VERIFIED 候选源。
- 样本同址 `0x63e48b725540a3db24acf6682a29f877808c53f2` 被标为 V2/V3-like/Pancake V3-like；类型冲突使池实现与费率均 UNVERIFIED。
- 1,037 笔；无 VERIFIED 主借方，候选上界 0%；V2/V3 类池存在于样本，但池 token/借方/费率 UNKNOWN。平均 Gas 0.045021 MON；4,148.19 笔/日；失败 0/1,037。
- 判定：UNKNOWN（RPC 受限，不能证明零本金，也不能估计需多少库存）。

## 总判

没有一条链达到“零本金可行”的全部证据门槛：六链的严格单笔借还占比均 UNKNOWN；已观察到的代币与借方余额覆盖只是上界。Polygon、PulseChain 的估算 Gas 浮存低于 $200；Base 超过 $200。其他链的 Gas 浮存虽低，也没有已验证借方。现证据不足以将任何链归为“需少量库存”或“需大额本金”；总体结论 UNKNOWN，不应宣称可零资本运行。若后续证明项目必须用自有代币库存，则按用户规则搁置。

## RPC 与证据异常

- 一轮完整链序探测计数（Polygon/PulseChain/Base/Arc/HyperEVM/Monad）：24/12/17/10/15/6；日志另含 PulseChain 一轮重复完整12次。方法为 `eth_chainId`、`eth_getCode`、`eth_call`；完整记录见 evidence JSONL。Monad第6次 `eth_call` 收到429即停。
- 重复启动的 RPC 脚本造成 `rpc_evidence.jsonl` 后续行交错/截断；可见 Polygon 有额外探测片段、PulseChain 有额外完整12次、Base 有至少6次额外请求片段。重试总数无法从损坏日志完整还原；Polygon 总调用可能超过40，违反本次预算上限。已停止后续探测。勿将完整行计数误认为实际总调用数；细节/时间戳/响应保存在 work 目录。
- 主资料文件 SHA256、计算脚本、JSON 与原始 RPC 输出在 [work evidence](NRF/work/)；来源：Balancer 官方合约实现 [FlashLoans.sol](https://github.com/balancer/balancer-v2-monorepo/blob/master/pkg/vault/contracts/FlashLoans.sol)；[Balancer费用说明](https://github.com/balancer/docs-v2-archive/blob/v2/getting-started/faqs/fees.md)；[Aave V3闪贷文档](https://www.aave.com/docs/aave-v3/guides/flash-loans)；[Morpho Blue文档](https://docs.morpho.org/developers/contracts/blue/)；[Uniswap V2 flash swap](https://developers.uniswap.org/docs/protocols/v2/guides/flash-swaps)；[Uniswap V3 pool.flash](https://developers.uniswap.org/docs/protocols/v3/guides/flash-swaps/getting-started)。链上代码/views 只验证部署/读数，不验证回调成功或历史深度。

## 输入指纹与工作树状态

`git status --short`：既有 ` M ops/c2/nevm/NRF/SPEC.md`；本任务新增此报告及 `ops/c2/nevm/NRF/work/`。未提交、未改既有 SPEC。

| 输入文件 | SHA256 | 输入文件 | SHA256 |
|---|---|---|---|
| arc_cyclic_txs.json | `2e7cfc5831c7d36d8e290971b573ba05e827217d2e2942005063862cba42031e` | arc_result.json | `1b934df7506e4c27f108dd486c9e860b59f869797e0d28840bf55bda4fc83eb8` |
| base0909_cyclic_txs.json | `d37ab55ce6c12f5ebb6011886be605dd5e93d5c845417d012b6f783001e27130` | base0909_result.json | `c0ffc8c773d5fbd87487f89f0ea87c689b8e96a81be6bc4f40bec7df98aa5b10` |
| base1011_cyclic_txs.json | `49165a425eed706955e4f9a8e9793ecc5be5a900e7522099b17ce92b530a879b` | base1011_result.json | `76cf53afa7c97b8f60137a01cab19e6b1317ee8dddfcd05a1e047788189e7c41` |
| base1012_cyclic_txs.json | `99f27b834a259c82bd0c0ece10767f202ceff5395efb80fb69f0477e8c1e794c` | base1012_result.json | `9b05ead7797613bdaa50a01a684ba3eaac73ac112df7e875a1d37aeca202dd1a` |
| hl_cyclic_txs.json | `a2beceda1d4759f014d3f4d2430dcc124f5b872e8b0d85945db6653cd31f3e6c` | hl_result.json | `b0b30b92860c108b66c471a03de4dbbe8871a3c88b4b4649f5d3456d3fb21773` |
| mon_cyclic_txs.json | `78a78c19238bd10317cc0c47b4f6fc0958d4ceaec645da06b83dbddd555f6db0` | mon_result.json | `e51a940be6261f8466818a929a32ca62c059f4be9fd8c93811266f95e4bb549f` |
| poly_cyclic_txs.json | `e5875c9377d91feb92f5e45d895a7b2c0c23abdacfb3f5fb9c1c67a7ca71d842` | poly_result.json | `477167edc123518798f1fac92a6978da96b7fb105be08aacc9288baa9cfd36fc` |
| pulse_cyclic_txs.json | `9113c6995b884e134866d3e246fbd06ecd0b8977c9845b26d12424b0ea887807` | pulse_result.json | `204e1afe5795a79f18884470c9d159a88899e46d8a07c7b2b5bca6cc6afaa73f` |

二级初验：Polygon 54笔、窗口7198秒、失败计数182、gas均值0.4122363361 POL已独立复算；5%七日公式值408.7221903 POL/$41.4560一致。仅接受公式算术，不接受为已证明我方周转需求。RPC预算/日志异常已ESCALATE；无新增RPC；候选匹配比例和不完整失败扫描由agy medium离线复核。
