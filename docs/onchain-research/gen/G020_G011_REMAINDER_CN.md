# G-020 G011 剩余机制部分收口（G-021裁决）

## 一级裁决附注
1. **Fables**：calendar/volatility 费用、veFABLES 锁仓收费与贿选、permissionless，均无一手支持 → 机制与收益改为 UNKNOWN，只保留"Uniswap v4 上的动态费 ve(3,3) 交易所"这个标题级事实。
2. **CoW AMM 的 Searcher 原子套利角色**：撤销 ABANDON，改为低成本待命（UNKNOWN，待补一手证据）。快照里并没有 batch/LVR/solver 原文。
- 本附注优先于066a571a中对应机制、收益、准入或ABANDON表述；状态为部分完成，全部11候选低成本待命，无可推进项。

## 接受范围与证据边界
- 11有界候选覆盖OTHER AMM、拍卖结算、RWA/股票、意图solver；RH优先，不宣称穷尽。
- 官方确认窗口新上线0、上线日期未知8、旧对照3；listedAt/adapter start不证明上线。
- 接受已核来源快照与原始getCode响应SHA；字节码存在仅证明该固定块有代码，身份、角色、代理实现不自动成立。
- Pass1/2累计23次免费RPC；RH约≤0.22rps；原响应保留repair1-raw/rpc_codes。code hash字段为0xhex字符串UTF8的SHA256，非解码bytecode哈希。
- Solon未取到有效快照、SODAX未抓取，来源支持不足仍UNKNOWN；网页失败不证明协议死亡。
- 可达净利、实际获利地址闭环、必要执行设施与维护成本、同尺度覆盖比均UNKNOWN；免费数据读取不代表免费执行。
- Fables只保留标题级事实；具体费率设计/收益分配/permissionless与相应爆发收益不可据此推出。
- CoW Searcher原子套利角色为LOW_COST_STANDBY（UNKNOWN待补证）；不再用现有快照否决该角色。
- 其余候选保留有来源的机制线索与准入限制；KYC等要求是权限约束，不把候选整体归放弃。
- G015统一低成本待命待补证；爆发期权为未量化假说；重评以一手机制/准入及真实成本收益证据为条件。
- 本轮仅执行一级裁决文字与矩阵修正，不派执行器、不第三轮、不补采、不启动新监控。

## 产物
- 原交付066a571a及repair1-result全部保留；已接受矩阵另存/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g020/G021-accepted。
- 主文档附注同步到candidate_economics说明_CN.md及矩阵primary_ruling_notes。
- candidate_economics.json SHA256 a5f6db9bb136bd5dcd441f2a6e06c6008cfe57c7419f10b39ffbc7714c456a16
- source_matrix.json SHA256 c9ba91360a1d9b2a49a4a9911ad97b5d2c492f866222aee86144b80acb48acc8
- 明细docs/onchain-research/gen/G020_CANDIDATE_DETAILS_CN.md；测试路径同步至已接受矩阵，未新增第三轮执行。
