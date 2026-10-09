# N012 Sui 严格循环候选重放

## 结果

冻结样本中**严格确认的 sender 直接本金循环为 0 笔**。有 **2 笔待核路径**具备 sender 资产净变化和方向型交易调用，但都带 borrow/flash 路径，且至少一个调用 package 身份缺少可核验的来源；因此它们只进 UNKNOWN 桶，不能作为直接循环收益或全样本上界。已接受候选金额、$/day、去最大 1%金额均为 0/0 的空集合描述，**不是全样本为零，也不是有效上界**。

| 口径 | 交易数 | 观测 A 正向金额 | 抽样外推 | 说明 |
|---|---:|---:|---:|---|
| 已证明 package + primitive 的 sender 直接闭环 | 0 | $0（0 笔） | $0/天（0 笔） | 只描述已证明集合；不代表总体上界 |
| 未核 package/资金来源的闭环形路径 | 2 | $0.0006040874 | $0.091283/天 | 仅两条审查样本的条件性外推；不得当作全样本上界或可达收益 |
| 去掉最大 ceil(1%) 的已证明集合 | 0（ceil(1%×0)=0） | $0（0 笔） | $0/天（0 笔） | 总体修剪值 UNKNOWN，因为存在未核路径与 575 笔缺失 commands |

以冻结 checkpoint PSU 为单位，`π=2,500/377,772=0.0066177483`，权重 `151.1088`；观测窗口为 `2026-10-08T16:20:22Z..2026-10-09T16:19:42Z`。价格只为两条审查样本提供代理：USDC 按 $1；SUI 使用冻结 Binance 1h **close**（2026-10-09 13:00 close $1.0572），该 close 代理不是 VWAP。两笔合计的抽样内价额为 $0.0006040874，乘 PSU 权重为 $0.0912829/天。该数不计为候选利润。

## 未核路径（人工复核入口）

| Tx / 浏览器 | sender 的 A 净变化（精确原始单位） | 路径及中间资产 | 不能计入的原因 | 原始 gzip SHA256 |
|---|---|---|---|---|
| [`7sHgF9k5rqnLQ9EH9G2vExbMjLFbfixxx7Af9Xg2zC4m`](https://suiscan.xyz/mainnet/tx/7sHgF9k5rqnLQ9EH9G2vExbMjLFbfixxx7Af9Xg2zC4m) | USDC `+379`（$0.000379）；SUI `-1,815,296` MIST | package `0x550e…bf63`, `cetus::swap_a2b`：USDC→WAL；package `0xe25c…2397`, `bluefin::swap_a2b`：WAL→USDC；sender WAL Δ=0 | 两个 package 均没有 N001 可核验的精确官方部署身份；另有借贷/flash 辅助调用，资金来源应单列 UNKNOWN | `69f12a394e6e4328748c3af8c3c73891944fe0d8a76cbc1ced17d56172589f61` |
| [`Cmvv27e62r5evg8QgUjHG5jkyYqcdXkggiABjou2QSLe`](https://suiscan.xyz/mainnet/tx/Cmvv27e62r5evg8QgUjHG5jkyYqcdXkggiABjou2QSLe) | SUI `+212,909` MIST（$0.0002250874）；其余 sender 资产字段无变化 | package `0xde2c…c772`, `swap_router::swap_exact_input`：SUI→DEEP；两个未核 Cetus package 的 `cetus::swap_a2b`：DEEP→BRAT→SUI；sender DEEP/BRAT Δ=0 | PTB 同时出现 `borrow_base` / `return_base`；不是已证的 sender 直接本金。FlowX 部署出处与 Cetus 升级 package 身份未由 N001 精确来源闭合 | `6bc9cfe7675043ae1b16ce43c9dd81edb57cc22b199d9650af881cff6062dd69` |

方向由 PTB command 的 package、module、primitive 和 type arguments 复核；这里只有 package 与调用路径未完整核实，故不强行归零，也不把名字含 swap 的 helper 当 DEX。原始明细、fee owner、gas summary 与小时价格字段在外置 derived cache 的 `summary.json`。

## 抽样与字段覆盖

- 采集总表确认 2,500/2,500 冻结 checkpoint，覆盖总体 377,772；唯一交易 digest 65,903。纠正 cache 中有 2,591 个原始 gzip 页；其余 74 页按 manifest 回退旧 `raw_checkpoints`，都在冻结 checkpoint 集内，并逐页核对 checkpoint、交易数、解压后响应 SHA 与 manifest。无新增采集、无改抽样帧。
- PTB 扫描计入 299 次已核 package 的真实 primitive（均为 Turbos package `0xd075…86e9c`；15 个 sender、1 个调用 package 类）。这些是执行调用数，不是套利者自有 package 聚类或套利收益。另有 1,166 次方向型 primitive 来自身份未核 package。
- `transactionJson.kind` 为非 programmable 的 24,932 笔记录无 `sender` 对象；575 笔标为 `PROGRAMMABLE_TRANSACTION` 但 `commands` 缺失。缺失 commands 的 575 笔不按零处理，令全样本候选上界、总交易漏失上限和总体去最大 1%指标为 UNKNOWN。数据里的 `balanceChangesJson` 由 owner/address 过滤；外部 owner、池、router 或 gas owner 资产均不归到 sender。
- 所有 65,903 笔均有 gas owner；6,858 笔 gas owner 与 sender 不同。审计 gas 净额只按 `computationCost + storageCost - storageRebate` 汇总为 `44,571,628,565 MIST`；此汇总不作为收入或交易成本指标。N012 上界不扣手续费/tips；sender 的 balanceChanges 已是执行后的净变化，因此不重复扣 gas。未核候选没有人为按 gross-up 加回 gas；storage rebate 已在上述审计净 gas 公式中减去。
- 交易级 DEX 自有 package 聚类、top1 候选金额/笔数均 UNKNOWN。严格集合为空时，严格集合内部 top1=0/0；不得推广至样本总体。N010 已取消绝对金额关闭线，这些数字只用于 N009 循环参考，不构成我方可达净利或链上可执行性判断。

## 三笔抽查与辅助函数负例

命令 `python3 tools/onchain_research/verify_sui_n012_samples.py --root .../run_20261009_corrected --output .../sample_verification.json` 实际读取 3 笔原始响应并断言 sender、owner=sender 的精确资产 Δ、方向、dust 与 helper 排除；退出码 0。三笔分别是：

1. `53JFCDQo8M8oWaBzakbqoPha4SdVVBkHg4Cz4Sv5bNk9`：sender USDC `+2,391`、SUI `−1,559,454` MIST；`cetus_flash_swap`、`cetus_swap_pay_amount`、`cetus_repay_flash_swap` 不计 DEX。另一个 package 调用 `swap_exact_in_direct` 不在已核 DEX package 清单中，缺少第二次已核 DEX 执行与首尾闭环证据。
2. `J3UTBodsqq6P8ckZcCNqbVNv7QX6DuxjW4fr8v5uPPy6`：sender SUI `+216,777` MIST；两个方向型 Cetus module 调用是 SUDENG→CERT→SUI，CERT sender 净变化精确为 0，但没有已证的 SUI→起始资产边，故不是闭环。
3. `c35zWefXCCg6XTm4oS5nxwbxbzwAqRSbftGHDF1iXfe`：sender USDC `+58,596`、SUI `−583,888` MIST；`cetus_flash_swap` / `cetus_repay_flash_swap` 为辅助调用，另有单个未知 package 的 `rfq_swap_base_for_quote`，没有第二个已核 DEX 调用。

样本原始 gzip SHA、SuiScan URL 和可重跑 assertions 写入 `sample_verification.json`。单独负例断言 `w::cetus_repay_flash_swap` 即使函数名含 swap 也不通过 DEX primitive 识别。

## 重现与文件

分析工具：`tools/onchain_research/nevm_sui_strict_n012.py`。完整输出位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/n012_20261009T204300Z/`：`summary.json`、`strict_candidates.jsonl.gz`、`all_nontrivial_cycles.jsonl.gz`、`sample_verification.json`。输入仅为 `run_20261009_corrected`、冻结 manifest/state、既有 N009 小时 close cache；原始 collection 未修改。

## 二级限定验收

三反证/UNKNOWN原始样本及helper负例实际复跑exit0；summary、严格空集合gzip及sample_verification SHA核对。接受完整冻结帧与已证直接集合0的范围描述，不据其推总体0。两个借贷路径仅诊断，575 commands缺失/未核包使总体上界及修剪值UNKNOWN；无20条已证候选时不制造top20。
