# R017 二级执行口径与边界

目标只回答Base Morpho <$1k清算是否达到只读影子准备条件，截止2026-10-09T06:00Z。主窗口为R016冻结的30天2384事件/1249独立tx，90天对照3224/1841。四桶依据偿还清算额，不叫全仓债务；现价桶仅初筛，历史估值可得后另给迁桶/误差。

t005_pool负责固定分层4桶×20distinct tx manifest及costs，t004_morpho负责其小额30仓健康度跨线，t003b_blockscout负责毛奖励定价与分桶竞争。全部luna medium，独立worktree和独立文件，先merge本线。manifest发布外盘T-004/R017/costs/sample_manifest.json，其他只读消费。已有R015/R016 receipt/健康raw先复用，避免重复访问；分析原文、price和oracle信息共享，旧raw不改。

数据源仅既已授权Morpho官方API和RpcPool官方/公共端点，不新增注册/费用/付费来源。首检查点30min：costs200begin，delay300begin，rewards10API POST。总体costs1200RPC begin/200MB，delay2400RPC begin/200MB，rewards100API begin/100MB。共享GraphQL .2RPS，RPC起始.5RPS以内、各端点≤2RPS。3连续全池/源失败或06Z保存checkpoint并停；健康检查、重试、403/429均计canonical，不改历史台账、不把begin+outcome两行计两次请求。公共优先，Alchemy只有真实全部失败/方法历史深度不支持时兜底并保留原因。真实head守卫，禁伪造last_head；固定UA，不绕限。

毛奖励历史USD可用则保留采样时点/粒度，近似需明确；否则事件块oracle给loan单位协议估值，不把现价代理升格历史值。DEX以成交块实际清算量quote资产→loan，可执行估值仍须考虑同块次序/路由/容量；费用L2+L1按tx一次，缺项unknown，批次不向每borrower任意均摊。callback额外gas、资金需求和利润归属不能由普通赢家receipt替代。

跨线必须仓位borrowShares/collateral、市场累计借款及利息、oracle、LLTV共同计算，遵循Morpho舍入/virtual shares。N块末态不能冒充清算前态。前序健康探测标区间，价格/状态不单调不能简单二分称首次；尽可能邻接健康/不健康证据和真实blocktimestamp。缺失仓位/历史读失败不填0延迟。

判定按一级R017：<$1k费后净利中位>0且延迟中位≥2块才能进入影子准备；充分样本若阈值失败则不进入并按一级口径证伪该小额路线。若证据无法判定，同样不进入，但写清数据阻塞范围，不能宣称全Morpho无利润。每桶必须报告有效n/unknown/样本分母、中位/P90、竞争top1/3和专吃小单份额；概率非随机样本不外推日收入。

不签名/部署/广播/交易/动资金，钱包/privatekey/RH/路由/生产服务全部不碰；无OP/PT追采或常驻重启。交付首段≤5行，actual命令输出、commit SHA、status、raw hash和canonical用量，二级逐项核验后合本线。零本金只读路径证据与可抢利润门槛分开。
