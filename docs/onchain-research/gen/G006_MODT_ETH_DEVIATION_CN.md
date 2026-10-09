[DONE] 结论：伪影（0.5% challenge 阈值转述错误；价格偏离真实，三实例当前都未达到自身门槛）。
更新于 Ethereum block 26154311（2026-10-09 10:39:47Z）；Multicall3 同块直接读 `getDeviation()` selector 0x89ab3532 及三地址价格、状态和配置。
9F983/D08d verified 源码公式分母为 backup；链上 `getDeviation()` raw=15422529023911801，即 Decimal(raw)×100/1e18=1.5422529023911801%。
ecE51 verified 源码公式分母为 (primary+backup)/2；raw=15595778009709824，即 1.5595778009709824%；若仅按backup分母计算为 1.571834794230359785…%，不是该实例链上getDeviation。
修正首版误标：ecE51的独立同块 raw 与 G001复读取一致；0x0434fe0b 实际是非payable `heal()`，不是偏离view；未调用该selector。
三者主价均高于备价；备价/主价=0.9848117、0.9848117、0.9845249，切换会降低抵押品报价。
IOracle价格为按1e36及资产decimals调整的原始整数：公式精度指数36+loan decimals−collateral decimals；cbBTC/USDT或USDC为1e34、cbBTC/EURCV为1e46、mHyperBTC/USDC为1e24。每实例两路价格尺度相同，偏离比值中decimals抵消。
实际阈值为2%、2%、5%；三者`isDeviant=false`、`isChallenged=false`、`isPrimary=true`、`challengeExpiresAt=0`。挑战锁7,200、7,200、10,800秒；恢复锁均28,800秒。
Morpho市场借款快照（2026-10-09 08:32:14Z）：9F983 cbBTC/USDT，LLTV 86%，$18,095,121.70，ID `0x4fe72543c5c95cd6b5f3cb516cd235ba882e2e705fe3424db6f99dfe5811d0d3`。
9F983 cbBTC/USDC，LLTV 86%，$839,118.35，ID `0xbc99de6a88904cd0e69042ad6f266e63182801f030c636507c3caf590ffd84fe`。
D08d cbBTC/EURCV，LLTV 86%，$3,096,582.35，ID `0xb5f8d5554d85b782d7080314bba3544983755a75eb5c432f5eae1c47c6af4da4`。
ecE51 mHyperBTC/USDC，LLTV 77%，$2,486,715.32，ID `0x51c6fa2e3ab990af15e95a8c91e93482d7a87068c60133e1c7e8000f91ec7618`；总借款快照$24,517,537.72。
T10 position快照08:43:18Z，过滤HF≤1.05、borrowShares≥1：只在第一市场找到一行，HF 1.038186、债务$68,034.14；Decimal按备价/主价折算HF=1.02241799531149672177，仍高于1。
该过滤快照范围内新增跨HF<1的仓位/债务为0，清算gross估算$0；不代表当前全量仓位。文件有2,508行，源脚本每页100、最多3,000；pageInfo.countTotal未保存，<1 share、缺页和当前仓位变化均UNKNOWN。
三代理implementation均已验证：前两克隆指向0x9B4655239E91dc9E1f7599bB88FBA41B4542de5B；ecE51指向另一个fully verified实现0xcC319eF091BC520cf6835565826212024B2D25EC，源码SHA256 `cee38f5d922e63827d17c27e0ec5b1b7d77f2f1349a0b8229481440361a72bb6`，6166-byte链上runtime与verified deployed bytecode完全匹配。
三份源码的challenge流程均无角色限制、`challenge()`/`acceptChallenge()`非payable且无押金条件；调用者承担原生币gas。到期不会自动切换，accept仍要求偏离大于该实例阈值并需有人调用。
理论上外部调用合约可在同交易先accept再调用Morpho `liquidate()`；仅作源码路径分析，未执行/编写发送代码；费用、偿还和退出流动性未计，不等于净利。
Blockscout地址日志各返回单条Initialized、`next_page_params=null`，无可见Started/Revoked/Accepted/Healing；私有准备意图不可见，UNKNOWN。
稀疏历史同块链上getDeviation：约1周前0.6435415321848255–0.6712356103388675%，1天前0.1322141675398057–0.1334884430974201%，1小时前1.4455068831496448–1.5740555326026426%，当前1.5422529023911801–1.5595778009709824%；只证明采样点，不证明连续或精确起点。
原始RPC、Blockscout响应、verified源码及SHA256清单：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/gen_g006_manifest.json`。
