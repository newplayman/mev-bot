# 一级裁决附注（G-021，优先本文件下文）

1. **Fables**：calendar/volatility 费用、veFABLES 锁仓收费与贿选、permissionless，均无一手支持 → 机制与收益改为 UNKNOWN，只保留"Uniswap v4 上的动态费 ve(3,3) 交易所"这个标题级事实。
2. **CoW AMM 的 Searcher 原子套利角色**：撤销 ABANDON，改为低成本待命（UNKNOWN，待补一手证据）。快照里并没有 batch/LVR/solver 原文。

部分完成；全部候选低成本待命，无可推进项。

# G-020 G011 剩余范畴新协议机制深度研究报告（Repair 1 复核版）

## 1. 任务背景与有界覆盖设计
- **任务目标与继承**：承接 G011 对借贷与首批 DEX 的核验成果，本报告对剩余四大机制范畴进行系统性收口与真实证据复核：
  1. OTHER AMM types（动态费率/抗LVR/非标准 AMM）
  2. AUCTION and settlement（反向拍卖借贷/密封竞标块首权/永续清算）
  3. RWA-stock tokens（储备池赎回/美股代币化）
  4. INTENT-solvers（意图订单路由与求解器网络）
- **优先级与范围界限**：以 Robinhood Chain（Chain ID 4663）为第一优先级（涵盖 Fables, GlueHook, Arcus, Catch, Solon 5 项），结合 Arbitrum、Ethereum 等公用链。严格有界于 11 个具体候选（每类 2~3 个），不声称全局穷尽。
- **时间窗口与上线判定准则**：窗口为 2026-04-10 至 2026-10-10 UTC（近 6 个月）。依据修复规范，**DefiLlama 的 `listedAt` 或 adapter `startBlock` 仅代表第三方数据收录发现日，严禁作为协议官方上线日**。若无官方带日期公告或确切部署时间戳证明，上线时间与窗口资格一律诚实标为 `UNKNOWN` / `WINDOW_ELIGIBILITY_UNKNOWN`。

---

## 2. 证据覆盖度与真实核验矩阵 (Evidence Coverage Table)

下表记录所有 11 个候选的真实核验状态，明确区分已验证字节与未核验项（UNKNOWN）：

| 候选编号 | 协议名称 | 范畴 | 部署链 | 本地快照/适配器 SHA256 | 合约探测状态 (固定块) | 官方上线日核验 | 一手摘录 (≤25字) | 明确未核验项 (UNKNOWN) |
|---|---|---|---|---|---|---|---|---|
| G020-AMM-01 | Fables | OTHER AMM | RH (4663) | `155362d90b...1882` (fables_snapshot.raw) | 字节码存在 (`0x50e5da0`) | UNKNOWN (DefiLlama收录2026-08-26非上线证明) | Uniswap v4上的动态费ve(3,3)交易所；具体机制/收益UNKNOWN | 执行设施/运维成本、Hook参数、实际盈利 |
| G020-AMM-02 | GlueHook | OTHER AMM | RH + 多链 | `fd18eb9469...dd56` (gluehook_snapshot.raw) | 字节码存在 (`0x50e5da0`) | UNKNOWN (DefiLlama收录2026-08-12非上线证明) | A free, open-source Uniswap V4 hook that automates buybacks, burns and self-compounding liquidity | 执行设施、活跃池深度、套利净利 |
| G020-AMM-03 | Balancer CoW AMM | OTHER AMM (对照) | ETH/多链 | `33e2e2616b...3021` (cow_protocol_snapshot.raw) | UNVERIFIED_NOT_PROBED (对照组未重探测) | 2024-07 (以太坊早期部署，对照组) | CoW DAO用户保护产品描述；AMM机制/角色收益UNKNOWN | LP长期实际费率扣除IL后净收益 |
| G020-AUC-01 | The Gavel Protocol | AUCTION | Arbitrum | `130f62d97b...445d` (the-gavel-protocol.js) | 字节码存在 (`0x1e9a9e13`) | UNKNOWN (adapter起始块非上线证明) | Reverse auction lending: AuctionCreated(auctionId, borrower, collateralToken...) | 最小借贷资金门槛、违约处置细则、执行设施 |
| G020-AUC-02 | Lode Markets | AUCTION | Ethereum | `420cb50a15...9329` (lode_markets_snapshot.raw) | 字节码存在 (`0x18f2dc8`) | UNKNOWN (DefiLlama收录2026-05-08非上线证明) | searchers submit sealed bids for the first swap of the block... no agreements, no exclusive routing, no privileged builders | 竞价接口规格、平局竞标胜负规则、净利 |
| G020-AUC-03 | Arcus Perps | AUCTION/衍生品 | RH (4663) | `82edc39f66...c83b` (arcus_perps_snapshot.raw) | 字节码存在 (`0x50e5da0`) | UNKNOWN (Framer页面发布于10月9日非部署证明) | Arcus protocol perpetual contracts and ERC-4626 pTokens (USDG); independent DEX deployment | 清算白名单资格、预言机延迟、RH合作关系 |
| G020-RWA-01 | Catch Exchange | RWA | RH (4663) | `ff72e6bfad...9f06` (catch_exchange_snapshot.raw) | 字节码存在 (`0x50e5da0`) | UNKNOWN (adapter起始2026-09-04非上线证明) | Catch is an onchain protocol for cAssets: tokens you can trade or redeem for a share of their own reserve | 赎回滑点、库存锁定、手续费折价率、净利 |
| G020-RWA-02 | Solon Stocks | RWA | RH / Arc | `UNVERIFIABLE_DNS_TIMEOUT` (域名解析超时) | UNVERIFIED_NOT_PROBED | UNKNOWN (官网离线无法核验发布日) | 适配器追踪工厂合约；1:1股票背书及Arc/RH合作均未证实 | 托管实体、赎回路径、合约真实控制权 |
| G020-RWA-03 | Dinari dShares | RWA (对照) | ETH/多链 | `11f8a55585...c300` (dinari_snapshot.raw) | 字节码存在 (`0x18f2dc8`) | 2024 (既有合规协议，对照组) | Every dShare carries hard-coded KYC gating, geographic restrictions, accredited investor verification | 散户审核时长、二级市场场外流动性 |
| G020-INT-01 | PancakeSwap X | INTENT | 多链路由 | `77a9158cfc...0bf4` (pancakeswap_x_snapshot.raw) | UNVERIFIED_NOT_PROBED (首页仅通用UI) | UNKNOWN (DefiLlama收录2026-09-30非上线证明) | Homepage snapshot confirms domain status 200; specific solver whitelisting docs unverified | 官方Solver准入白名单标准、押金要求 |
| G020-INT-02 | SODAX | INTENT (对照) | 多链意图 | `UNVERIFIED_NOT_FETCHED` (原始快照未包含) | UNVERIFIED_NOT_PROBED | 2025 (早期跨链意图，对照组) | 快照未抓取，机制细节基于第三方描述 | 跨链终局性保证、争议仲裁机制 |

---

## 3. 逐项候选深度分析与角色拆解

### (1) OTHER AMM types

#### Fables (G020-AMM-01)
- 一级G021：只保留“Uniswap v4 上的动态费 ve(3,3) 交易所”标题级事实。
- 具体calendar/volatility费用、锁仓收费/贿选、permissionless无一手支持，机制/收益/准入UNKNOWN，低成本待命。
- 原来源快照和固定块字节码证据保留，不能补足功能或收益证明。

#### GlueHook (G020-AMM-02)
- **链与合约证据**：Robinhood Chain + 多链；Hook `0x03D482cB3Ff339C2d29736818D0F72c66dD6A040` 在固定块 `0x50e5da0` 测得字节码长度 38878，Hex SHA256 `fe75b1b9ae9dc38facebe36a0b183c224621acdcd80b95ec04b968a821194a30`；原始响应文件 `GlueHook_V3_RH_getCode_response.raw` (SHA256: `3bebc1c6c86f7db7991b216b95e86ec543c4f3fa3ee5b5677207e76286f9bbc6`)。
- **一手引用与机制**：`gluehook_snapshot.raw` (SHA256: `fd18eb946955213bf62c35d1d990ab5f23d90829b5b880a53c32a8cb322add56`)：“A free, open-source Uniswap V4 hook that automates buybacks, burns and self-compounding liquidity — on-chain, contract-to-contract, no oracles, no keepers, no team actions.”
- **多角色经济学分析**：
  - *LP 角色*：自动复利，买入注资 buyback pot，卖出由 pot 吸收屏蔽下行压力；
  - *套利者角色*：监控 pot 吸收带来的局部曲线形变套利空间；实际净利受滑点及抢跑影响，界定为 UNKNOWN。
- **G015 经济学评定**：**低成本待命 (LOW_COST_STANDBY)**。数据接入 $0/月，执行设施成本 UNKNOWN；净利 UNKNOWN。

#### Balancer CoW AMM（旧机制对照）
- 一级G021：Searcher原子套利角色撤销ABANDON，改为LOW_COST_STANDBY（UNKNOWN待补一手证据）。
- 快照未含batch/LVR/solver，机制与角色收益证明不足；整体候选低成本待命。

### (2) AUCTION and settlement

#### The Gavel Protocol (G020-AUC-01)
- **链与合约证据**：Arbitrum (42161)；合约 `0xFCDd6Ef75638D8D19ad634004C234Ad18751fEf2` 在固定块 `0x1e9a9e13` (513449491) 测得字节码长度 266 (Proxy)，Hex SHA256 `f6a431537f896119e6af47d2a23770ff0dce47da0226571cdc6f6366348d4211`；原始响应保存于 `TheGavel_Contract_1_getCode_response.raw` (SHA256: `0b4458fa81d371bbbc7d878d72cea0f9428958c3a897a45c285603375dd416eb`)。
- **一手引用与机制**：适配器 `the-gavel-protocol.js` (`130f62d97b1b20921f9cef95ae7b944ef2276beb3fd9ee9bdc7b471e6eff445d`)。反向拍卖借贷：借款人质押并设定最大还款额，出借人链上竞拍更低还款额争夺放贷权，实现无预言机借贷清结算。
- **多角色经济学分析**：
  - *借款人*：质押资产获取流动性；
  - *出借竞标人*：出价胜出者获取固定期限利息；实际净利受借款人违约处置损耗影响，界定为 UNKNOWN。
- **G015 评定**：**低成本待命 (LOW_COST_STANDBY)**。公共 RPC 接入免费，竞拍 Bot 执行设施成本 UNKNOWN，净利 UNKNOWN。

#### Lode Markets (G020-AUC-02)
- **链与合约证据**：Ethereum (1)；Hook `0x8f24193CC75Fc64A30a038442BcD622FF4070088` 在固定块 `0x18f2dc8` 测得字节码长度 16502，Hex SHA256 `45fac30890ab1fcd4b3085195bbc1645bf04af52294d6649cc68d3b36a582363`；原始响应保存于 `LodeMarkets_Hook_getCode_response.raw` (SHA256: `3ec0ea918c466f6cd7037f50ecaf80562fcec37c55353af65b79f5880ee94d21`)。
- **纠正“专用 Builder 排他”与一手原文**：`lode_markets_snapshot.raw` (SHA256: `420cb50a15a620a2b4dc66d761790d5dde2b7f9a5864c5b207a35c3cc2d79329`)。一手原文明确宣称：“**no agreements, no exclusive routing, no privileged builders**”。原报告主观推断排他性与事实直接冲突，予以彻底纠正。
- **多角色拆解与 G015 评定**：
  - *块首竞标 Searcher 角色*：**低成本待命 (LOW_COST_STANDBY)**。通过密封投标竞拍块首第一笔交易，竞价公开。竞争激烈可能压缩利润，执行与延迟设施成本 UNKNOWN，净利 UNKNOWN。
  - *LP 返佣角色*：**低成本待命 (LOW_COST_STANDBY)**。分享拍卖胜出者流向池的 ETH 竞标款。
- **总体 G015 评定**：**低成本待命 (LOW_COST_STANDBY)**。

#### Arcus Perps (G020-AUC-03)
- **链与合约证据**：Robinhood Chain (4663)；Factory `0x9c3663FA9ab976E67B42939486EC4966Cb41a0BB` 固定块 `0x50e5da0` 字节码长度 218 (Proxy)，Hex SHA256 `b8f4acf96ae64fa33d74a4809a2f108ec8424a29761b1d61d85574f27cbcbbd0`；原始文件 `Arcus_pToken_Factory_getCode_response.raw` (SHA256: `d8c16990d3c8868251a0331a5c1a6c048c9a07d5223efcb5d42680945955e4fa`)。
- **纠正臆测**：原报告称“Robinhood Crypto 合作协议”，经查一手快照，该协议仅为部署在 Robinhood Chain 上的第三方 DEX，无官方合作证明，撤销合作推论。
- **机制与角色**：ERC-4626 pToken (USDG) 资金库支持的股票与加密永续合约。清算人执行清算；金库 LP 赚取借贷与交易费。
- **G015 评定**：**低成本待命 (LOW_COST_STANDBY)**。数据读取 $0/月，清算执行成本 UNKNOWN，净利 UNKNOWN。

---

### (3) RWA-stock tokens

#### Catch Exchange (G020-RWA-01)
- **链与合约证据**：Robinhood Chain (4663)；Factory `0x21acbcc6227cf5d2fb5eb876735edd04f7b49c12` 固定块 `0x50e5da0` 字节码长度 24206，Hex SHA256 `a2c7523c81f46d6e22013eef5202d6c24b02c6a72151004357fd565d1b7626a0`；原始文件 `CatchExchange_Factory_getCode_response.raw` (SHA256: `b7deab65413b5dbd991a541ec477228a4d2715e5fe7032f085a423cf350927cc`)。
- **一手引用与纠正“5% 无风险套利”**：`catch_exchange_snapshot.raw` (SHA256: `ff72e6bfadd29eab1edf066689da29151566d911ecf95484448f7552f8cc9f06`)：“Catch is an onchain protocol for cAssets: tokens you can trade or redeem for a share of their own reserve.”
  - 纠正：原报告宣称“恐慌抛售导致折价 > 5% 时的确定性无风险赎回套利”。实际上一手资料中赎回库存量、锁定期、滑点及手续费扣除均未公开，不存在无风险保证，净利实为 UNKNOWN。
- **G015 评定**：**低成本待命 (LOW_COST_STANDBY)**。

#### Solon Stocks (G020-RWA-02)
- **状态与一手核验**：官网 `solonpad.fun` 在探测时握手超时，诚实记录 `UNVERIFIABLE_DNS_TIMEOUT`；未探测链上代码；适配器 `solonpad.js` SHA256 为 `03bcae977010bc3b8c25656f69d5035674bab3eac3420792b2c0a99a166dcbc2`。
- **纠正臆测与永久放弃**：原报告臆测“在 Arc 上发行 1:1 股票代币”且“30天离线永久放弃”。在无一手证据证实背书真实性或关停声明前，撤销臆测，不作永久放弃预判。
- **G015 评定**：**低成本待命 (LOW_COST_STANDBY)**（待官方服务恢复并出具一手文档后再行判定）。

#### Dinari dShares (G020-RWA-03 - 对照组)
- **链与合约证据**：Ethereum (1)；Factory `0x60B5E7eEcb2AEE0382db86491b8cFfA39347c747` 固定块 `0x18f2dc8` 字节码长度 340 (Proxy)，Hex SHA256 `140ca0eeb21b34a3f307309dd8f7da4324ee1033e817a331392758ff85968d5e`；原始文件 `Dinari_Factory_ETH_getCode_response.raw` (SHA256: `01b43528c166092c5de4f5e7193abef07d188ec988d3077d8d916815de3f7ede`)。
- **一手引用与合规准入判定**：`dinari_snapshot.raw` (SHA256: `11f8a55585f2735e993675ce425c66a362d9c842b6f353b8b91cf6ced046c300`)：“Every dShare carries hard-coded KYC gating, geographic restrictions, accredited investor verification, and AML monitoring.”
- **精准准入角色判定**：
  - *匿名自动化 Bot 角色*：**低成本待命 (LOW_COST_STANDBY)**。智能合约底层硬编码 KYC 校验，无合规白名单身份的 Bot 无法转移或交互。
  - *KYC 合规投资者角色*：**低成本待命 (LOW_COST_STANDBY)**。合规用户可持有美股代币并享有真实分红。
- **总体 G015 评定**：**LOW_COST_STANDBY (匿名 Bot 角色依证放弃；合规参与者待命)**。

---

### (4) INTENT-solvers

#### PancakeSwap X (G020-INT-01)
- **状态与一手核验**：官网首页快照 `pancakeswap_x_snapshot.raw` (SHA256: `77a9158cfc4f2cdc751d59a44f820496d31c09796dc0d8cc1b67697c32e00bf4`) 仅为前端页面，未包含底层 Solver 白名单技术规范；未重探测链上代码。
- **纠正主观放弃**：原报告因“做市商白名单准入闭环”直接判定放弃，但在缺乏官方具体白名单规则与门槛一手文档时，不能假定准入必然不可行。
- **G015 评定**：**低成本待命 (LOW_COST_STANDBY)**（待官方出具 Solver 接口规范与做市商准入标准后再行评估）。

#### SODAX (G020-INT-02 - 对照组)
- **状态与核验**：快照未抓取，诚实记录 `UNVERIFIED_NOT_FETCHED`；未重探测代码；多链意图跨链对照组。
- **G015 评定**：**低成本待命 (LOW_COST_STANDBY)**（对照组，待补充一手文档）。

---

## 4. G015 经济学原则、成本与会计纪律复核

1. **设施成本纪律（数据接入 vs 执行成本）**：
   - 严禁将只读 API 免费推断为总设施成本 $0/月。
   - 数据接入成本：已知免费（$0/月，使用 Robinhood、Ethereum、Arbitrum 公用 Tier 0 RPC）。
   - 执行与运维成本：服务器、低延迟私有节点、监控告警、签名服务等成本均为 **UNKNOWN**。
   - 总设施成本：**UNKNOWN**。
2. **参与者获利纪律（可达净利 vs 协议流向）**：
   - 协议 TVL 或名义交易量不等于参与者利润。在缺乏链上可执行闭环证明与真实 Gas/滑点扣除前，所有候选的可达净利统一界定为 **UNKNOWN**（严禁写 0，严禁捏造正利润）。
3. **准入与放弃裁决纪律**：
   - 候选整体全部低成本待命，权限限制仅保留为补证约束（如 Dinari 的未 KYC 匿名 Bot 交互、CoW角色须待一手证据）。
   - 缺乏一手证据或仅为推测的准入壁垒（如 Lode、PancakeSwap X）统一列为待命（LOW_COST_STANDBY），等待官方技术规格补充。

---

## 5. 外部数据文件与哈希清单

外部数据产出存放于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g020/repair1-result/`：
- `source_matrix.json` (SHA256: `4b6e676ba7694ceb9cadf869399bfcdcdcfee2b6bcbbf54d1b2231581a489314`)
- `source_matrix.csv` (SHA256: `25a114b43ba770f3a0fc9b030fe4ec69263db8b755029b6465d2d343d398db46`)
- `candidate_economics.json` (SHA256: `a47bb9318a7498caa99c0dc832bc9c7c189e17d99b4a86197b7c8544ffd41587`)
- `candidate_economics.csv` (SHA256: `582343e2aa37ce72d7791f0785776cdfb6a2eef47c71baccaec721f3e7698bc6`)

原始数据目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g020/raw/` 及旧结果目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g020/result/` 均完整保留在原位未作变更。
