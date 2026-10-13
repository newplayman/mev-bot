[DONE] PARTIAL/UNKNOWN: 6链严格单笔借还可行性全为 UNKNOWN；严禁立项实施
# NEVM 闪贷与零库存可行性终审报告（2026-10-13 修正版）

## 安全事故与 RPC 完整性披露（Safety Incident）
- 事故说明：首轮探测依规串行（间隔 1.23–3.19s），但在后台多进程重复启动，导致 `rpc_evidence.jsonl` 后续写入交错与截断损坏。
- 调用超限：Polygon 计划限额 40 次，首轮记录 24 次，损坏行第 7 行含 22 次、原始日志含 24 次，实际调用至少 46 次，发生**预算超限违规**。
- 429 熔断语义：Monad 首轮第 6 次调用（05:32:14Z）及重复运行第 4 次（05:32:50Z）遇 HTTP 429。经核实，“遇 429 停止”仅在脚本内将本链设为 `stop_chain=true` 退出，未跨进程阻断全局任务。所有探针已彻底停机，严禁二次重试。

## 总览
| 链 | 链上 VERIFIED 闪贷源与费率 | 候选代币借方正余额匹配比 | 7日 Gas 浮存（5% / 15% 观察日频）| 终审判定 |
|---|---|---:|---|---|
| Polygon 137 | Balancer V2 Vault (0); Aave V3 Pool (5 bps) | UNKNOWN (观察代币匹配 92.6%) | 408.722 / 1,226.167 POL ($41.46 / $124.37) | UNKNOWN |
| PulseChain 369 | Balancer V2 Vault (0) | UNKNOWN (观察代币匹配 85.8%) | 5,950,629.543 / 17,851,888.628 PLS ($59.52 / $178.55) | UNKNOWN |
| Base 8453 | Balancer V2 Vault (0); Morpho Blue (0) | UNKNOWN (观察代币匹配 96.4%) | 0.3053 / 0.9158 ETH ($761.42 / $2,284.27) | UNKNOWN |
| Arc 5042 | 无 (Vault代码异常返回0x; Morpho无代码) | UNKNOWN (候选上界 0%) | 浮存下界 $4.41–$13.24; 真实成本 UNKNOWN | UNKNOWN |
| HyperEVM 999 | 无 (Vault代码异常返回0x; Morpho无代码) | UNKNOWN (候选上界 0%) | 浮存下界 $12.23–$36.69; 真实成本 UNKNOWN | UNKNOWN |
| Monad 143 | 无 (Vault/Morpho均无代码; 遇429) | UNKNOWN (候选上界 0%) | 浮存下界 $1.70–$5.09; 真实成本 UNKNOWN | UNKNOWN |

## 口径说明与语义纠偏
- 过滤规则：剔除 `suspect=true` 与 `lp_op=true`；Base 合并 0909/1011/1012 三窗口；日频 = 合格数 / 窗口秒 × 86,400。
- 候选匹配语义纠偏：表内百分比仅代表该套利交易的正流代币在已验证借方地址查到正的 ERC-20 `balanceOf`。这**既不代表可借流动性深度**，**也不代表套利所需起始本金或执行路径**，更不能作为全局可行性上界。Aave Pool 合约地址本身的 ERC-20 余额通常不是 aToken 的实际可借流动性；Vault 部署与视图存在亦不证明 flashLoan 功能处于启用/未暂停状态。
- m10 扫描与浮存说明：只有 Polygon/PulseChain/Base 完成了全窗口扫描（失败比 3.37 / 1.53 / 1.35）。Arc/HyperEVM/Monad 的 m10 扫描状态为 `NOT_RUN`，元数据中呈现的“0 失败”系未扫描所致，绝非真实零失败率。因此其浮存仅能作为零失败假设下的下界情景浮动，不能作为完全计费的确定成本。Base 采用窗口简单均价 ($2,494.30) 与 Gas 加权价 ($2,497.83) 浮存均超过 $200 门槛。
- 跨池类型冲突：样本中大量池地址存在多重类型冲突（Polygon 12 处、PulseChain 760 处、Base 229 处、Monad 84 处；例如 Monad 池 `0x63e48b...` 同时被标记为 7 种类型），缺乏 token0/token1/fee 证据，V2/V3 借还原子兼容性均为 UNKNOWN。

## 分链核实明细
- **Polygon (137)**：VERIFIED Balancer Vault (`0xBA12...F2C8`, fee=0) 与 Aave V3 Pool (`0x794a...14aD`, premium=5 bps)。Morpho 无代码排除。54 笔合格交易中 50 笔 (92.6%) 至少含一种借方非零余额代币。浮存估算 $41.46–$124.37 (<$200)。但单笔借还路径与流动性深度未知，判定 UNKNOWN。
- **PulseChain (369)**：VERIFIED Balancer Vault (fee=0)。Morpho 无代码排除。5,379 笔合格交易中 4,615 笔 (85.8%) 匹配借方余额代币。浮存估算 $59.52–$178.55 (<$200)。未验证原子回调与借款深度，判定 UNKNOWN。
- **Base (8453)**：VERIFIED Balancer Vault (fee=0) 与 Morpho Blue (`0xBBBB...FFCb`, code=31248 字节, domain 视图有效, fee=0)。2,433 笔合格交易中 2,346 笔 (96.4%) 匹配借方代币。7 日 Gas 浮存高达 $761.42–$2,284.27，远超 $200 限制；且原子兼容性未证，判定 UNKNOWN。
- **Arc (5042)**：Balancer Vault 返回 5,496 字节但 fee 视图为空，Morpho 无代码，无 VERIFIED 闪贷源。78 笔合格交易仅 4 笔 priced，m10 状态 NOT_RUN。浮存下界 $4.41–$13.24。无可用借方且真实失败成本未知，判定 UNKNOWN。
- **HyperEVM (999)**：Balancer Vault 返回 4,220 字节但 fee 视图为空，Morpho 无代码，无 VERIFIED 闪贷源。219 笔合格交易，m10 状态 NOT_RUN。浮存下界 $12.23–$36.69。判定 UNKNOWN。
- **Monad (143)**：Balancer 与 Morpho 均返回空代码 (0x)；余额调用遇 429 停止。无 VERIFIED 闪贷源。1,037 笔合格交易，m10 状态 NOT_RUN。浮存下界 $1.70–$5.09。判定 UNKNOWN。

## 终审结论
没有一条链能够证明“零本金闪贷原子套利可行”。所有 6 条链的单笔借还原子可行性全为 **UNKNOWN**。根据用户全局规则，在无法证明零资本可行且证据不足时，**严禁立项实施，就地搁置**。
