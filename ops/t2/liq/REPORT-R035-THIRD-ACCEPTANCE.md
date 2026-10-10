[BLOCKED] R035 ARMED返修已通过父验收；竞争池原始样本已解阻，启动证据schema仍待原预算内接入。
核验冻结HEAD be342d82e7cf43a7a921ddf162d44eba04157293，50 fake stdout已存在且SHA复算；父独立ARMED carry/summary+保锁抽测2 passed in0.09s。
ARMED未决账本原反例已修：carry拒绝未决、summary保留nonce，UNKNOWN锁定，未发NOT_SENT_DISCARDED消解。
G018/R029扫描源SHA核实，17509帧；top1 1113/1113候选恢复，6 distinct literal池地址命中；top2 1408/1408恢复，12命中。
该证据纠正“两样本不含池⇒全池不可识别”，当前matcher确有命中；router-selector只取命中交易，不能selector单独判池或宣称因果backrun。
启动缺口：main仍要求旧method/candidates、WETH/USDG及单router-selector组>=5；G018模板多组且证据格式不同，实际会被闸门拒绝。
已交原唯一luna medium writer续修独立G018证据schema和启动准入：签名hash+真实同池Swap日志join、>=5distinct、源SHA/router-selector/目标精确一致；旧schema兼容，不伪造pair。
fake需main新schema E2E及tamper/错池/错selector/重复hash不足5拒绝；原硬截止2026-10-10 04:08Z，无新预算。
若预算内无法接完，完整diff与准确schema gap交一级审；当前模板禁用，未合本线、未部署、未运行20次。
证据和净scope diff：T001/R035-THIRD-ACCEPTANCE/。本轮不以笼统ABI缺失或授权不足代替实际启动缺口。
