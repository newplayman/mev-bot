unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级 agy gemini-3.8-flash-medium，独立只读复核，不是既有合约作者，默认medium；不派下级。交付目标2026-10-13T21:00Z，一级最终截止10/15 06Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g2-contract-review-20261014，基准43c7568b439db321ac3337bdfa3b93cfd4de6689。
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g2-contract-review-20261014
用户已要求 G2 独立安全复核：不要接受作者或旧测试“PASS”当结论，逐点源码完整调用链核证。
仅读 contracts/MorphoLiquidator.sol，SHA必须53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4；test/MorphoLiquidator.t.sol / MorphoLiquidatorFork.t.sol；collateral_policy.py；sender/s1_gates.py；必要本地接口/pins。可读 ART 对应 out/MorphoLiquidator.sol/MorphoLiquidator.json 验现有产物/pins，但不构建/安装/联网。
禁止修改源码/配置/生产/其他WT/提交；不RPC/SSH/读钱包或任何secret/签名广播/资金/key2/删除；证据仅写DATA，RSS<300MB。S1当前已获用户t2冒烟授权，仅该窗口执行；manifest冻结15项不可改，本任务不下开批指令。
清单，每项逐条 PASS/FAIL，缺动态证据标UNKNOWN，不假PASS，附file:line与反例输入/调用次序：
1 回调仅固定Morpho且正确session，不能重复/重入/改变session参数；Uni/Aero回调验证池/方向/数量，不被任意外部回调偷钱。
2 route不能替换收款方/spender/pool，允许外部calldata的每字段如何约束，任意token approvals风险。
3 不用初始已有loan/collateral/intermediate/protected余额补贴亏损；多跳/残留/rounding/恶意token路径。
4 利润验证token可信/白名单绑定，decimals/报价或伪token不能造利润。
5 中间资产与受保护余额不能消耗；明确保护集合与没有受保护的资产。
6 还款前initial+repaid+minProfit与还款后initial+minProfit两路径不混；真实transfer及Morpho取还款顺序/allowance对应；定位是否由同样检查重复/漏掉。
7 owner提现/救援/approval权限范围，是否live session可提现；权限/角色变更是否可绕session。
8 fee-on-transfer/rebasing/hooks/未知代理被拒。顾问写“可升级代理排除”与用户显式发行方白名单(cbBTC/weETH及已批地址)有冲突：用户现行许可优先；分开写字面顾问是否满足、当前用户白名单实际拒放、由谁控制upgrade/pause的残余风险。绝不可擅改/偷偷排除已批币。
区分链上强制、sender policy、仅研究metadata、未被强制四类；每个FAIL给最小反例和修复建议，但不改代码。不得把owner可信假设当第三方不可利用证明。
交REPORT_CN.md<=40行，CHECKLIST.md详细逐项file:line，manifest.json含读过文件SHA/blob/基准/git status前后；commands.stdout+exit真证。可用纯离线静态反例，不运行会删fixture或需forge联网的测试；静态审查范围明确，未测试不声称测试过。报告不自动批准LIVE或重启。若源码pin漂移先BLOCKED保留证据。
