[DONE] PARTIAL/UNKNOWN: 6链严格单笔借还可行性全为 UNKNOWN；证据不足，保持不立项
# NEVM 闪贷与零库存可行性终审报告（2026-10-13 修正版）

## 安全事故与 RPC 完整性披露（Safety Incident）
- 事故说明：完整记录中单轮间隔约1.23–3.19s；两轮并发后Polygon最短任务间隔0.578825s，但在后台多进程重复启动，导致 `rpc_evidence.jsonl` 后续写入交错与截断损坏。
- 调用超限：Polygon 计划限额 40 次，首轮记录 24 次，损坏行第 7 行含 22 次、原始日志含 24 次，按完整原文和日志时间戳去重，实际调用至少 48 次，发生**预算超限违规**。
- 429 熔断语义：Monad 首轮第 6 次调用（05:32:14Z）及重复运行第 4 次（05:32:50Z）遇 HTTP 429。经核实，“遇 429 停止”仅在脚本内将本链设为 `stop_chain=true` 退出，未跨进程阻断全局任务。本线定向进程抽查未见残留；不再追加RPC探测。

## 总览
| 链 | 已证部署/view与费率读数（不保证闪借可用） | 候选代币借方正余额匹配比 | 7日 Gas 浮存（5% / 15% 观察日频）| 终审判定 |
|---|---|---:|---|---|
| Polygon 137 | Balancer V2 Vault (0); Aave V3 Pool (5 bps) | UNKNOWN (观察代币匹配 92.6%) | 408.722 / 1,226.167 POL ($41.46 / $124.37) | UNKNOWN |
| PulseChain 369 | Balancer V2 Vault (0) | UNKNOWN (观察代币匹配 85.8%) | 5,950,629.543 / 17,851,888.628 PLS ($59.52 / $178.55) | UNKNOWN |
| Base 8453 | Balancer V2 Vault (0); Morpho部署/view有效；费率未链上核验 | UNKNOWN (观察代币匹配 96.4%) | 0.3053 / 0.9158 ETH ($761.42 / $2,284.27) | UNKNOWN |
| Arc 5042 | 无 (Vault非空代码但fee视图无效; Morpho无代码) | UNKNOWN (本轮余额匹配未证明) | 4.4126 / 13.2379 USDC；零失败gas情景 $4.41–$13.24; 真实成本 UNKNOWN | UNKNOWN |
| HyperEVM 999 | 无 (Vault非空代码但fee视图无效; Morpho无代码) | UNKNOWN (本轮余额匹配未证明) | 0.1427 / 0.4282 HYPE；零失败gas情景 $12.23–$36.69; 真实成本 UNKNOWN | UNKNOWN |
| Monad 143 | 无 (Vault/Morpho均无代码; 遇429) | UNKNOWN (本轮余额匹配未证明) | 65.3652 / 196.0956 MON；零失败gas情景 $1.70–$5.09; 真实成本 UNKNOWN | UNKNOWN |

## 口径说明与语义纠偏
- 过滤规则：剔除 `suspect=true` 与 `lp_op=true`；Base 合并 0909/1011/1012 三窗口；日频 = 合格数 / 窗口秒 × 86,400。
- 候选匹配语义纠偏：表内百分比仅代表该套利交易的正流代币在已验证借方地址查到正的 ERC-20 `balanceOf`。这**既不代表可借流动性深度**，**也不代表套利所需起始本金或执行路径**，更不能作为全局可行性上界。Aave Pool 合约地址本身的 ERC-20 余额通常不是 aToken 的实际可借流动性；Vault 部署与视图存在亦不证明 flashLoan 功能处于启用/未暂停状态。
- m10 扫描与浮存说明：只有 Polygon/PulseChain/Base 完成了全窗口扫描（失败比 3.37 / 1.53 / 1.35）。Arc/HyperEVM/Monad 的 m10 扫描状态为 `NOT_RUN`，元数据中呈现的“0 失败”系未扫描所致，绝非真实零失败率。因此其浮存仅能作为零失败假设下的gas情景，不能作为完全计费的确定成本。Base 采用窗口简单均价 ($2,494.30) 与 Gas 加权价 ($2,497.83) 浮存均超过 $200 门槛。
- 跨池类型冲突：样本中大量池地址存在多重类型冲突（Polygon 12 处、PulseChain 760 处、Base 229 处、Monad 84 处；例如 Monad 池 `0x63e48b...` 同时被标记为 7 种类型），缺乏 token0/token1/fee 证据，V2/V3 借还原子兼容性均为 UNKNOWN。

## 分链核实明细
- **Polygon (137)**：VERIFIED Balancer Vault (`0xBA12...F2C8`, fee=0) 与 Aave V3 Pool (`0x794a...14aD`, premium=5 bps)。Morpho 无代码排除。54 笔合格交易中 50 笔 (92.6%) 至少含一种借方非零余额代币。浮存估算 $41.46–$124.37 (<$200)。但单笔借还路径与流动性深度未知，判定 UNKNOWN。
- **PulseChain (369)**：VERIFIED Balancer Vault (fee=0)。Morpho 无代码排除。5,379 笔合格交易中 4,615 笔 (85.8%) 匹配借方余额代币。浮存估算 $59.52–$178.55 (<$200)。未验证原子回调与借款深度，判定 UNKNOWN。
- **Base (8453)**：VERIFIED Balancer Vault (fee=0) 与 Morpho Blue (`0xBBBB...FFCb`, 代码31248十六进制字符（15623字节）, domain视图有效；闪贷接口/费率仍UNVERIFIED)。2,433 笔合格交易中 2,346 笔 (96.4%) 匹配借方代币。7 日 Gas 浮存高达 $761.42–$2,284.27，远超 $200 限制；且原子兼容性未证，判定 UNKNOWN。
- **Arc (5042)**：Balancer Vault 返回 5496十六进制字符（2747字节）但 fee 视图为空，Morpho 无代码，无 VERIFIED 闪贷源。78 笔合格交易仅 4 笔 priced，m10 状态 NOT_RUN。零失败gas情景 $4.41–$13.24。本轮未证明可用借方，真实失败成本未知，判定 UNKNOWN。
- **HyperEVM (999)**：Balancer Vault 返回 4220十六进制字符（2109字节）但 fee 视图为空，Morpho 无代码，无 VERIFIED 闪贷源。219 笔合格交易，m10 状态 NOT_RUN。零失败gas情景 $12.23–$36.69。判定 UNKNOWN。
- **Monad (143)**：Balancer 与 Morpho 均返回空代码 (0x)；余额调用遇 429 停止。无 VERIFIED 闪贷源。1,037 笔合格交易，m10 状态 NOT_RUN。零失败gas情景 $1.70–$5.09。判定 UNKNOWN。

## 终审结论
没有一条链能够证明“零本金闪贷原子套利可行”。所有 6 条链的单笔借还原子可行性全为 **UNKNOWN**。按一级本任务要求，结论未证实前不立项、不写执行器代码；保留只读结网研究。证据不足不等于证明需要自有本金，不能据此判放弃。

## 二级最终验收与证据入口
- 两轮部分接受，不做第三轮：六链原子可行比例/所需本金均UNKNOWN；部署/view与明确标注的gas公式情景可保留，成功回调/可借深度未证明。
- 输入共9287笔，合格9200笔；原agy摘要10296/9140错误，audit.py重跑输出可证。候选匹配比仅沿用初轮统计，二轮未独立重算，不作可行性证据。
- Arc/HyperEVM/Monad表中金额是零失败假设下的gas情景；不是实际成本下限保证。USD换算使用已记录原生币价格，不把未定价套利收益当美元。
- 失败比是同signer失败笔数/合格循环笔数的机械比值，不是我方失败概率；按成功笔gas估失败费只是情景假设，七日累计消耗不等于最低现金周转需求。
- Base按窗口简单均价情景$761.42/$2284.27；按gas加权价情景$762.50/$2287.50。
- 实际RPC调用总数仍UNKNOWN；完整原文去重已证下界137/369/8453/5042/999/143=48/36/34/20/30/10；Polygon超40且全任务间隔小于1s。
- 原始两轮报告、RPC与输入hash见NRF/work/、NRF_AUDIT/；独立核对脚本acceptance_verify.py/acceptance_check.json。agy审计JSON中RPC/语义部分为硬编码，不能冒充脚本独立计算；audit时间06:00Z亦为硬编码，非采集时刻。
- 地址索引：Balancer候选Vault `0xBA12222222228d8Ba445958a75a0704d566BF2C8`；Polygon Aave候选Pool `0x794a61358D6845594F94dc1DB02A252b5b4814aD`；Base Morpho候选 `0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb`；原始getCode/eth_call、代币地址与余额均在NRF/work/rpc_first_complete_records.jsonl。
