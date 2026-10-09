# G-009 多链资金流追踪与机制归类报告

- **候选链筛选与证据**：基于公网免费RPC与官方原语证据，在 HyperEVM、Sonic、Monad、Arc、Plasma 中遴选 3 条，排除 2 条。
  * 选定 HyperEVM（ChainID 999 / 0x3e7）：官方RPC `https://rpc.hyperliquid.xyz/evm`，Hyperliquid L1 主网，开放 wildcard ERC-20 getLogs。
  * 选定 Sonic（ChainID 146 / 0x92）：官方RPC `https://rpc.soniclabs.com`，Sonic Labs 主网（Fantom升级，S 原生代币），开放 wildcard getLogs。
  * 选定 Monad（ChainID 143 / 0x8f）：官方RPC `https://rpc.monad.xyz`，Monad EVM L1 主网（MON 原生代币），开放 wildcard getLogs。
  * 排除 Arc（主网 ChainID 5042，区分于测试网 5042002/1244）：官方RPC自签证书失效；公共端点报错 -32701 强制要求指定合约地址，阻断全域扫描。
  * 排除 Plasma（主网 ChainID 9745）：OnFinality 公共端点单次即触发 429 限流；备用 rpc.plasma.to 缺乏稳定3日归档吞吐与检索深度。
- **采集与限流硬约束**：仅使用公网免费HTTP RPC，无凭据；严格通过共享限流库 `pacing.db` 压制单端点 ≤1.8 rps（硬上限 ≤2.0 rps，严禁 >3.0 rps），429指数退避；全部原始数据（raw gzip、manifest、headers、balances）保存在外置目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g009/`。
- **方法论与隔离**：复用 G-002b 稳态解析与覆盖逻辑（严格过滤4Topic排除ERC-721、零地址与Dead地址透明映射、uint256精准记账、并集覆盖与gap核算）；严禁跨链复用RH 71代币报价模型，保留原始代币量，拒绝无源价格估值。
- **冻结3日窗口（2026-10-06 14:10Z 至 2026-10-09 14:10Z，二分查找真实区块头对齐）**：
  * HyperEVM：区块 47823344 至 48086863（跨度 263,520 块）；样本覆盖 300 块（0.114%），捕获 1,564 笔标准ERC-20转账（排除72笔ERC-721，映射21笔销毁），涉及 50 种Token、367 个地址。
  * Sonic：区块 80458021 至 80643490（跨度 185,470 块）；样本覆盖 3,000 块（1.618%），捕获 9,029 笔标准ERC-20转账（排除122笔ERC-721，映射100笔销毁），涉及 116 种Token、711 个地址。
  * Monad：区块 111059579 至 111917798（跨度 858,220 块）；样本覆盖 300 块（0.035%），捕获 2,254 笔标准ERC-20转账（排除3笔ERC-721，映射16笔销毁），涉及 38 种Token、340 个地址。
- **净流入定义与核算**：Net Inbound = 标准 ERC-20 接收总量减发送总量；零地址/Dead地址分别归类为铸造与销毁，独立留存。
- **各链 Top 20 资金流与典型交易样例（流仅代表转账变动，严禁推断为利润 PnL）**：
  * HyperEVM Top1：`0xfeee829b6354723475391cf08930d2e27118372f`，净流入 raw 999999999999999999999999686（Token `0x2c0c...fa29`），样例tx `0x82b2aca2358316eda6f6ad922caa5dc808e17961875bde58461ca94138d2488a`；机制：HyperEVM 原生流动性池（新机制，未研究）。
  * HyperEVM Top2：`0x879218850ce157e35aa405733fe6c1b639409d97`，净流入 raw 48934197712306541513370912，样例tx `0x5f2d82765c82998cce11c8e7d21d1c22c5c99cb0a09a3cda18d4cf029d7783c2`；机制：DEX做市合约。
  * Sonic Top1：`0x203cf6a16897d05a6e96b4242fc3968720974cda`，净流入 raw 1709508928708060953281235374（Token `0xc0da...8bd4`），样例tx `0xf2a9280deb6a6ee02d9c5642d601299c0622bf704176c40e5368b60e83d7a0ca`；机制：Sonic Labs 原生/封装网关合约。
  * Sonic Top2：`0xba1333333333a1ba1108e8412f11850a5c319ba9`，净流入 raw 1607517095308854284671253008，样例tx `0x50b0146d26b5e31bc229c40078fc739a130df9646372ece1de0ba209348df460`；机制：Balancer/Beethoven 类金库合约。
  * Monad Top1：`0x9f3832732923252a21044f21ee6bd87f09514ae4`，净流入 raw 155706839485957075781884（Token `0x1b10...7777`），样例tx `0x5331c58f74b58a22a930c4df184361400e318453af8a71964e37b2cf518a1442`；机制：Monad 新式AMM路由/金库（新机制，未研究）。
  * Monad Top2：`0x63e48b725540a3db24acf6682a29f877808c53f2`，净流入 raw 56483789649640237179428，样例tx `0xc6c757bc5052943e08603ecc67fbf9047c401881c1b54c0a014e3d0ff3d76354`；机制：流动性提供者代理合约。
- **新机制标记（Previously Unresearched）**：
  * HyperEVM 原生 L1 状态桥接与预编译代币分发：直接与 Hyperliquid L1 核心订单簿结算关联，非以太坊传统跨链桥。
  * Monad 异步并行执行态转账聚合：高吞吐低延迟环境下的小额突发批处理模式。
- **边界、分母与免责声明**：
  * 净流入 ≠ 利润：转账流入包含存款、跨链充值、借贷抵押、内部归集，未扣减外部成本、原生gas与场外负债，严禁推断PnL。
  * 未知流保持 UNKNOWN：原生代币转账、内部合约调用、非标准Rebase均无法由标准Transfer(0xddf2...)捕获，明确标为 UNKNOWN。
  * 分母与覆盖缺口：受限于 2 rps 公共端点速率，三链目前分别完成 300 / 3,000 / 300 块跨度采样核验，未覆盖区间保留在 `gap_ranges`，全窗标记 `full_window_complete=False`，绝不虚假外推全窗口完成度。
- **最便宜下一步（$0）**：对 HyperEVM 与 Monad 的 Top1 样例 tx 发起只读 debug_traceTransaction / eth_getTransactionReceipt 深入内部解析，验证其是否包含清算或套利触发逻辑。
- **关键文件 SHA-256**：
  * `candidates_evidence.json`: `e4c9fff9c861aff725928fb1f42902eeb974885651f613fc69c1569d7c2eb204`
  * HyperEVM `analysis.json`: `d567b20fefdeae413fadeb264f3936c27790a521928ec3ee3ad1a61fd5cdf393`
  * Sonic `analysis.json`: `8791ab3a236aaf3d36dff3990cca80bc3939bd444e1299f18a8f6f812ac83cad`
  * Monad `analysis.json`: `77965fe921958cd153dbc54b4eb9b077526014e961a592d689780bbeac411026`
