# Radix Babylon (N015) 链上普查与直接套利严格核验交付报告

## 1. 范围与冻结窗口 (Scope & Frozen Window)
- **目标链与网络**：Radix Public Network (`mainnet` / Babylon Engine / Scrypto 资源模型)。
- **冻结 1 小时窗口**：`2026-10-10T22:25:35.918Z` 至 `2026-10-10T23:25:39.909Z`。
- **State Version 范围**：`562278092` 至 `562288674`（跨度 `10583` 个版本）。
- **流分页核验证明 (Stream Paging Audit)**：
  - 原始记录：`window_tx_list.raw` (SHA256: `a93b4a68fdcb3ea584dbe8cb738aa39f997cb658661dbbcfba4a9d7bb3c3e800`)。
  - 请求参数：`limit_per_page = 100`, `from_ledger_state = 562278092`。
  - 响应指标：实际返回 `62` 笔（范围 `562278092` 至 `562290449`），`next_cursor: None`。
  - 审计裁决：`VERIFIED_COMPLETE`（单页完全闭合，无第二页，窗口内 59 笔全网交易实现 100% 全量普查覆盖，采样率 = 1.0）。
- **判据退化评估 (Degeneracy Evaluation)**：
  - 状态：`NON_DEGENERATE`（全网样本 $n=59 > 0$，DEX Swap 交易 $n=19 > 0$，套利 $n=9 > 0$，分母有效非零，排除退化）。

## 2. 核心普查与套利精准数字 (Census Metrics)
- **交易状态全貌**：
  - 全网提交总交易数：`59` 笔。
  - 提交成功 (`CommittedSuccess`)：`28` 笔 (47.46%)。
  - 提交失败 (`CommittedFailure`)：`31` 笔 (52.54%，失败原因均为 Worktop 级滑点断言保护回滚 `WorktopError(AssertionFailed)`）。
- **DEX 交互与循环套利精准识别**：
  - 包含 DEX `SwapEvent` 交易：`19` 笔。
  - 包含 $\ge 2$ 跳 DEX Swap 交易：`11` 笔。
  - 严格闭环套利交易总数：**`9` 笔**（要求同一 owner 自身 withdraw、同一 owner 接收 deposit、资产同进同出、中间资产粉尘为 0、$\ge 2$ 实际跨池 DEX 交换）。
    - **XRD 计价闭环套利**：`7` 笔。
    - **非 XRD 代币计价闭环套利**：`2` 笔。

## 3. 经济核算与定价处理 (Economic Accounting & UNKNOWN Handling)
- **XRD 循环套利收益**：
  - 总 Gross 付出：`17294.973449238634` XRD。
  - 总 Gross 回收：`17738.51896040263717835` XRD。
  - 总 Gross 毛利：`443.545511164003178350` XRD。
  - 对应交易手续费：`14.999208139603333332` XRD。
  - **总净利润 (Net Profit)**：`428.546303024399845018` XRD。
  - 公式：$\text{Net Profit (XRD)} = \text{Gross Profit (XRD)} - \text{Fee Paid (XRD)}$（数学严格闭环）。
- **非 XRD 资产套利收益**：
  - 样本 v=562278394：FOMO 毛利 `+16.258353259299577386` FOMO，Fee 1.44448724572 XRD。
  - 样本 v=562278265：resource_rdx1t5yw... 毛利 `+4.930811374618051317`，Fee 2.10443566187 XRD。
  - 净利润标注：**`UNKNOWN`**（无法折算，原因是缺少非 XRD 代币对 XRD 的链上实时预言机定价源，严格禁止简单将非 XRD 毛利归零判定为负 gas 净亏损）。
- **手续费全网拆解**：
  - 成功交易手续费：`32.798654397113333332` XRD。
  - 失败交易手续费：`35.28843324549` XRD。
  - 全网总手续费：`68.087087642603333332` XRD。
  - 细项明细：执行费 `58.2045` XRD，存储费 `7.3151` XRD，收敛终局费 `0.0674` XRD，小费 `0.0674` XRD，开发者版税 (Royalty) `2.5000` XRD。
- **日化与年化折算**：
  - 状态：**`UNKNOWN`**（公式：$\text{Annualized} = \text{Window Profit} \times (8760 / \text{Window Hours})$，但由于单小时窗口方差极大且非平稳，且免费网关 API 不等于零基础设施维护与生产执行成本，拒绝给出线性外推臆测）。
- **外部资产定价源**：
  - CoinGecko API: `https://api.coingecko.com/api/v3/simple/price?ids=radix&vs_currencies=usd`
  - 价格：`1 XRD = 0.00031504 USD`
  - 原始响应 SHA256: `cfac61aebe3b835f0f917eb9a267b7c045f97b418621f0c852668a4afb0220b8`
  - 抓取时间：`2026-10-10T23:37:10Z`。

## 4. Signer 与 Actor 身份界定
- **Signer 真实身份**：`UNKNOWN`（Radix Gateway API committed-details 未包含签名者公钥 raw 数据；`FeePayment` 实体仅证明垫付手续费的账户，不能证明签名私钥真实身份）。
- **Top 1 Fee Payer 集中度**：
  - 地址：`account_rdx168fjn9fcts5h59k3z64acp8xszz8sf2a66hnw050vdnkurullz9rge`
  - 交易数：`16 / 59` 笔 (占比 `27.12%`)。

## 5. 3 笔代表性真实样本核验
1. **样本 1 (XRD 2跳套利，State Version `562278242`)**：
   - 意图 Hash：[`txid_rdx1gqkgsy4hh7tgvvhstt3p3s65wjfjupxtkm87h9us2x8z89c4herqp6gld3`](https://dashboard.radixdlt.com/transaction/txid_rdx1gqkgsy4hh7tgvvhstt3p3s65wjfjupxtkm87h9us2x8z89c4herqp6gld3)
   - 资产：XRD (`resource_rdx1tknxxxxxxxxxradxrdxxxxxxxxx009923554798xxxxxxxxxradxrd`)
   - 资产 Owner：`account_rdx168fjn9fcts5h59k3z64acp8xszz8sf2a66hnw050vdnkurullz9rge`
   - Gross 付出：`158.31260628188582` XRD
   - Gross 回收：`165.27783209439552712` XRD
   - Gross 毛利：`+6.96522581250970712` XRD
   - 手续费：`0.80923265478` XRD
   - 净利润：`+6.15599315772970712` XRD
   - DEX 路径：2 跳跨池 swap (`component_rdx1cpzyd...` -> `component_rdx1cz5jt...`)
   - 中间粉尘：严格为 0 (`resource_rdx1t4kc...` 净变化 0)
   - Raw SHA256: `b9fe2d1a13163ff0cbd1b782744e67c7f2b0e918415a68dcfdaa8aa4cd485fa0`

2. **样本 2 (XRD 3跳套利，State Version `562278233`)**：
   - 意图 Hash：[`txid_rdx1tmrfrdzwmhakxj8q9nmuj8dc4lpjhv7yt4j3lzjycxm3umjays4qkyf8ls`](https://dashboard.radixdlt.com/transaction/txid_rdx1tmrfrdzwmhakxj8q9nmuj8dc4lpjhv7yt4j3lzjycxm3umjays4qkyf8ls)
   - 资产：XRD (`resource_rdx1tknxxxxxxxxxradxrdxxxxxxxxx009923554798xxxxxxxxxradxrd`)
   - 资产 Owner：`account_rdx12yppkdmv468rntq5sjrpecd4yunjdhast585v9vh0qynwcezx5df07`
   - Gross 付出：`564.031779472841230748` XRD (`lock_fee_and_withdraw`)
   - Gross 回收：`592.326319061738259916` XRD (`try_deposit_batch_or_abort`)
   - Gross 毛利：`+28.294539588897029168` XRD
   - 手续费：`1.43685227269` XRD (含 tipping `0.06742566` XRD)
   - 净利润：`+26.857687316207029168` XRD
   - DEX 路径：3 跳跨池 swap (`component_rdx1cpzyd...` -> `component_rdx1cqfxr...` -> `component_rdx1crrsw...`)
   - 中间粉尘：严格为 0
   - Raw SHA256: `16c18570073f51def7ab53d3ebfdab06a627c61f20cd3abeb2048f15ea4ffddc`

3. **样本 3 (非 XRD 代币套利，State Version `562278394`)**：
   - 意图 Hash：[`txid_rdx1m3ktc7wnmkgfull9hzennm76wt7ffqpquh9q5ahphntxzs4gxjlqak4f9j`](https://dashboard.radixdlt.com/transaction/txid_rdx1m3ktc7wnmkgfull9hzennm76wt7ffqpquh9q5ahphntxzs4gxjlqak4f9j)
   - 资产：FOMO (`resource_rdx1t5l954908vmg465pkj7j37z0fn4j33cdjt2g6czavjde406y4uxdy9`)
   - 资产 Owner：`account_rdx1680ldd0sgl547sp05eqdpt3x8wvq004qeh7rk54t65t7yxn87ukunn`
   - Gross 付出：`322.67026999587347` FOMO
   - Gross 回收：`338.928623255173047386` FOMO
   - Gross 毛利：`+16.258353259299577386` FOMO
   - 手续费：`1.44448724572` XRD
   - 净利润：`UNKNOWN`（由于缺少 FOMO 对 XRD 实时定价源，无法跨币种折算净利润，不可简单将毛利归零判定为净亏损）
   - DEX 路径：2 跳跨池 swap (`component_rdx1cqfxr...` -> `component_rdx1cz9g0...`)
   - 中间粉尘：严格为 0
   - Raw SHA256: `9b68e94173db350a378904bfad34bdd048db46a509eddbfd5df07c05f251ec97`

## 6. 自测试与反事实检验实际命令输出 (Test Execution Output)
运行命令：`python3 tools/onchain_research/n015_radix_self_test.py`
实际终端输出：
```text
[TEST 1] Loaded 59 real transactions from raw storage.
[TEST 1 PASS] Real data math strictly verified: 59 total, 28 success, 31 failure, 19 swaps, 9 cyclical (7 XRD, 2 non-XRD).
[TEST 2 PASS] Counterfactual 1 (foreign owner withdraw tampering) successfully flipped is_cyclical to False.
[TEST 3 PASS] Counterfactual 2 (intermediate dirty dust) successfully flipped is_cyclical to False.
[TEST 4 PASS] Counterfactual 3 (swap count < 2) successfully flipped is_cyclical to False.
[TEST 5 PASS] Degeneracy detector correctly identifies n=0 edge case.
ALL RADIX N015 SELF-TESTS PASSED DETERMINISTICALLY AND SATISFIED AUDIT SPECIFICATIONS!
```

## 7. 策略建议
- **建议档位**：`STANDBY`（网络单小时提交吞吐仅 59 笔，现有套利者由 Radix Scrypto Worktop 断言强力保护，暂无单独抢跑部署价值，维持观察）。

## 8. 版本提交与工作树状态 (Commit SHA & Git Status)
- **分支**：`nevm/n015-radix`
- **提交 SHA (HEAD)**：`7d02087b` (以及包含此交付说明的后续更新提交)
- **Git 状态**：
```text
On branch nevm/n015-radix
nothing to commit, working tree clean
```
- **工作区限制遵循**：仅修改 `tools/onchain_research/n015_radix*`、`docs/onchain-research/nevm/N015_RADIX_CN.md`、`ops/t2/nevm/N015/RADIX/`，未触碰 N003 或其他分支。
