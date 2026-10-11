# N015-THORCHAIN 研究交付记录

## 1. 范围与数据源
- 冻结时间窗口：`2026-10-10T23:17:14.441982149Z` 至 `2026-10-11T00:17:17.15144928Z`（跨度 `3602.71s`）
- 区块高度范围：`28189706` .. `28190287`，总块数 `582`
- 窗口内全网总交易数：`N=3462`，本次抽样拉取 `n=1662` 笔（覆盖率 `48.0%`）
- 探测端点与结果：公开免key节点Tendermint RPC（`https://thorchain.ibs.team/rpc`）、THORNode API（`https://thorchain.ibs.team/api`）、Liquify、Rorcual均200 OK；NineRealms与ThorSwap存在网络防护/阻断已真实记录落盘
- 缓存唯一路径：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/THORCHAIN/20261011T001337Z`

## 2. 核心判据与退化审计
- 退化状态：`True`
- 退化原因：`DEGENERATE_CANDIDATE_SET: Zero strict cycle candidates observed in sample (candidates=0 in window sample n=1662 of N=3462)`
- 严格循环定义：同owner、同资产A gross付出又回收且净正、中间资产近0、>=2次真实DEX成交
- 内部机制排除：THORChain跨池swap底层经由RUNE中转（RUNE hop）为协议内撮合路径，非同owner套利，严格排除
- 跨链异步排除：原生外部链inbound/outbound涉及外部共识与TSS多签出站，属异步未闭合线索，严格排除

## 3. 会计核算与费用事实
- 采样交易总原生网络费：`1776421105073` rune_satoshi（约 `17764.2111` RUNE）
- 退款/取消产生损耗：`0` rune_satoshi
- USD定价折算：无法折算，原因是缺少链上受信任的无假定原子USD成交对账汇率，保留RUNE原生单位与raw-only会计；不猜测stablecoin=1 USD
- 执行成本与覆盖比：设施免费!=0执行成本，单笔基础网络费0.02 RUNE；可达净利分子为0/缺证，覆盖比标定为UNKNOWN

## 4. 样本实核（3笔真实链上交易）
1. 限价/退款单：`966179243EC702345964B1534421E5BB1D95860305BFC264F212363B61759275`（高度 `28190260`，RAW SHA `91f3f7274ed92439...`）-> REJECT_UNPROVEN
2. 跨池Trade资产兑换：`D4F5051535A372D67F19921A921542FF30138F1723C47E85E3D77FAE6F59801C`（高度 `28189706`，RAW SHA `11382067d1372d17...`）-> REJECT_UNPROVEN
3. 验证人预言机批处理：`04D7B1870A4BD625F0D1FF09E68C15ED5F901A02E3D3857900F8E7B0A33150D9`（高度 `28189706`，RAW SHA `11382067d1372d17...`）-> REJECT_UNPROVEN

## 5. 建议结论
- 严格闭环数：`UNKNOWN (not proven zero; zero candidate in sampled=1662/3462 (48.0%) sample)`
- 可达日净利：`UNKNOWN: 缺少正样本，无法折算，原因是缺少闭环候选交易与受信任的无假定原子USD成交汇率`
- 研究建议档位：`低成本待命（研究建议）`
