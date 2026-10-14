# 冒烟收口后同批改码规格（准备稿；2026-10-13T21:12:22Z）

状态 WAIT_SMOKE_CLOSE / NOT_DISPATCHED。依据PROTOCOL19:49Z B.0-2及INBOX21:10Z。真实发送代码执行器指定t2-c112 codex gpt-6-luna high；二级统筹/独立验收。此文件只备妥同批范围，尚不派码，不授予签名/广播/部署/LIVE权限。

启动条件：收到R5真实最小交易与完整收尾原证，二级核tx/receipt/15块确认、实际gasUsed/effectiveGasPrice/l1Fee、余额差与原ledger续记一致。只读PASS或预计费用不满足；预算不足停、回执/资产/费用UNKNOWN不满足。实际失败成本从已确认健康早退revert实际费用取，不以预飞GPO上界代替。启动时另钉当时基准与新独立WT，并补冻结manifest完整SHA；当前7db2d1bb/16文件R5 manifest e09b2545…保持不动。用户本人授权的R5不得自动覆盖新批次。

| 同批项 | 具体变更 | 必要验收 |
|---|---|---|
| B.0-2利润与出价 | 普通档minProfit=max($0.50,20×实测失败成本)；bid≤预期净利40%，取消$1.50死上限；沿现日gas/$40余额/-$10累计止损 | actual fee含L1的原证和计算，边界数值/UNKNOWN fail closed；不动P7无名义cap规则 |
| B.0-2监控范围 | 监控241市场；执行仍逐代币/registry许可，不自动把全部监控行变可执行 | 241监控与执行白名单分开，未审/恶意/缺数据不签；全量HF<1评估含低minProfit记录 |
| F-R1 | sender签前独立核每一hop pool等于官方factory推导地址；Uni/Slipstream按token对+fee或tickSpacing，Aerodrome按token对+stable等实际factory键。可读getPool或采用经核官方CREATE2参数，不能用未经证实initCodeHash。配置/manifest钉官方factory与方法 | 不依赖route_quote_producer的声明或cache；从池实际token0/token1/fee/spacing等形成独立闭环，匹配方向/kind和路由拓扑；错误pool/假factory/不匹配/zero pool/未知参数/RPC失败均0签0广播，实际入口mock有请求账与sentinel |
| F-R2许可 | 每一中间币只允许{USDC,WETH,EURC,cbBTC}∪已审抵押品白名单，按Base精确合约地址与审核registry，拒symbol/issuer冒名，未审/UNKNOWN一律不签 | 独立sender入口测未知中间币、伪symbol、大小写归一、已批准cbBTC/weETH边界，不因许可代理而放开FoT/rebasing/hooks |
| F-R2收尾 | 对本笔loan/collateral/所有中间币及已有受保护资产集合逐资产取签前/收尾余额，记录delta/残余；新中间币留存与旧本金减少分开，未知不记0 | partial fill新增残留、旧资产变化、重复token去重、balanceOf/RPC/持久化失败与预算不足均实际mock；残余逐项明示，未完成收尾不得签下一笔，不自动兑换/提现/清理 |

全批只码+离线测试，无SSH/真实RPC/key2/钱包/私钥/真实签发/生产启停/付费开户，不删除fixture/目录，不提交他人分支。所有mock临时/缓存外置持久，单进程RSS<300MiB。纯mock不代替实际发送授权；联网只读预飞由二级另核授权预算，不沿用R5预算profile做新策略预飞。

交付：精确diff/SHA/blob/git status，sender/prelaunch全量与S0相关回归完整stdout/exit及反例翻转；证明新验证未被profit/crash路径绕过。二级再派非作者独立复核ACCEPT及真实录制golden fixture回放，更新G1第⑥项，六项全过才交一级LIVE信封；不自行开LIVE。

F-R3由一级写LIVE信封：用户许可已审发行方代理保持，告知发行方升级/暂停/黑名单和标准token语义变化的残余风险，不能承诺所有升级异常仅损失gas。此项不夹带“全排代理”改码，二级不替用户接受风险。真钱路径新SHA须绑定新的用户LIVE信封。

## 一级18:03Z接续：启动条件已满足，已实际派码
K1在T112已真实最小交易+完整收尾，本轮0RPC重核四行追加结算/旧账SHA通过，旧WAIT_SMOKE_CLOSE被覆盖。当前唯一钱码luna high agent /root/probe_lite_sign_send_draft，WT/规格/基准9ed4bc2c见SPEC-S1-LIVE-B0-FR-20261014T1803Z-CN.md与S1-LIVE-CODE-ACTIVE.json。只写码/离线测，无key/真实RPC/部署/LIVE。18:35Z目标，独立+golden+新机dry+一级终审随后，不占RH执行器。
