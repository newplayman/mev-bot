# N-001 Stellar 桌面核验报告（N001_XLM_DESK_CN）

## 一、概述与执行基准
- **目标链**：Stellar (XLM)
- **执行角色**：三级执行器（wt-nevm-n001-xlm / 分支 `nevm/n001-xlm`）
- **核验窗口**：2026-10-09 至 2026-10-10（UTC）
- **基准目标**：依据 N-000 与 N-001 规定，核验 Stellar 的免费公共数据端点、DEX 程序与合约清单、排序机制与官方依据、公开 MEV 统计、以及 N-002 检测规则在 Horizon/Soroban 数据格式下的字段完备性与可实现性。

---

## 二、免费数据端点与实测记录

### 1. 端点清单与实测响应

| 端点名称 | 官方/提供方 URL | HTTP 方法 | 实测状态 | 延迟 (ms) | 官方/文档限额 | 可回溯深度 | 响应 SHA256 / 状态说明 |
|---|---|---|---|---|---|---|---|
| **SDF 官方 Horizon** | `https://horizon.stellar.org/` | GET | 0 (EOF) | 5037.94 | 3,600 次/小时 (1 rps) | 全历史 | 本地环境遭遇 SSL/TLS EOF 阻断，原因 UNKNOWN（无握手/证书/DNS对照，因果未证实，无原始响应体） |
| **SDF 官方 Soroban RPC** | `https://mainnet.soroban-rpc.stellar.org/` | POST | 0 (EOF) | 5007.94 | UNKNOWN (公共限额) | 约最近 7 天 (RPC 限额) | 本地环境同上遭遇 SSL/TLS EOF 阻断，原因 UNKNOWN |
| **LOBSTR 公共 Horizon** | `https://horizon.stellar.lobstr.co/` | GET | **200 OK** | 2661.23 | **UNKNOWN**（无 RateLimit 标头，不承诺固定限额，保守执行 ≤0.5 rps） | **全历史**（实测可回溯 >30天） | `5be6978b4f364280e97f05d439c9e8bf48cb80abb4efabc2ff0ba7d9b834aa5e` (gz 已留存) |
| **LOBSTR Horizon 费率状态** | `https://horizon.stellar.lobstr.co/fee_stats` | GET | **200 OK** | 850.60 | **UNKNOWN**（不承诺固定限额） | 当前账本状态 | `56135997cecd53b475e4ae166f2adb1493c99138e14e9088622c311fb2cf1a61` (gz 已留存) |
| **LOBSTR 最新账本** | `https://horizon.stellar.lobstr.co/ledgers/64855546` | GET | **200 OK** | 1440.30 | **UNKNOWN**（不承诺固定限额） | 最新（2026-10-09 16:31Z） | `d25d4666be108d54f52dbd38c8d501b2defbd818dda4df64c63cba1febe9d6d0` (gz 已留存) |
| **LOBSTR ≥24h 历史账本** | `https://horizon.stellar.lobstr.co/ledgers/64838046` | GET | **200 OK** | 2568.34 | **UNKNOWN**（不承诺固定限额） | 24h 前（2026-10-08 16:13Z） | `4e4d41db9936714c529206ee8240383e3068218dc693dd041e2cb09d03c87071` (gz 已留存) |
| **Phoenix Hub 统计 API** | `https://stats.phoenix-hub.io/api/pools` | GET | **200 OK** | 1467.44 | **UNKNOWN** | 当前活跃池 | `325c275bd909b20973efcbcee3867f11749515b34dbd0a789748f895fb0e6b19` (gz 已留存) |
| **Soroswap 主网部署配置** | `https://raw.githubusercontent.com/soroswap/core/main/public/mainnet.contracts.json` | GET | **200 OK** | 616.07 | GitHub 静态文件限额 | 主网合约版本配置 | `099322a55bff69a5a58621ee3579ec410b2c5770f8c97ac578b3ce7a2c35e054` (gz 已留存) |

### 2. 真实性与限额策略
- **证据存储**：所有成功探针的原始返回均经 gzip 压缩留存于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/evidence/`，校验清单在 `manifest.json`。
- **限额执行策略**：LOBSTR Horizon 响应中未包含 `X-RateLimit-*` 标头，官方公共限额为 **UNKNOWN** 且不提供 SLA 保证；在 N-002 数据采集过程中，严格遵循保守调用策略：**≤0.5 rps**（请求间隔 ≥2.0 秒），遇到 HTTP 429 实行指数退避，禁止切换 IP 规避。所有探测与元数据请求统一计入限额开销。
- **历史深度评估**：Stellar 平均每 5 秒生成一个账本，24 小时约 17,280 个账本（实际边界须以 Horizon `closed_at` 二分查找冻结，不得使用固定常数推断）。实测在 LOBSTR Horizon 上查询当前最新账本 64855546 及 24 小时前账本 64838046（甚至测试 30 天前账本 64337000），均能在 1~2.5 秒内完整返回，深度完全满足 N-002 的 24 小时全量或抽样回溯需求。

---

## 三、主流 DEX 程序 ID / Package / 合约地址清单

| DEX 名称 | 类型 / 协议层 | 官方 URL / 仓库 | 合约地址 / 标识符 | 来源与凭证 |
|---|---|---|---|---|
| **Stellar Classic SDEX & 原生 AMM** | 原生协议层（Stellar Core 内建） | [Stellar SDEX 文档](https://developers.stellar.org/docs/learn/fundamentals/liquidity-on-stellar-sdex-liquidity-pools) | 无独立智能合约地址；通过内置操作码执行：<br>• `path_payment_strict_send` (op 13)<br>• `path_payment_strict_receive` (op 2)<br>• `manage_buy_offer` (op 12)<br>• `manage_sell_offer` (op 0)<br>• `liquidity_pool_deposit` (op 22)<br>• `liquidity_pool_withdraw` (op 23) | Stellar 官方开发文档及 Core 源码规范（CAP-0038 内置 AMM） |
| **Soroswap** | Soroban 智能合约 AMM（Uniswap v2 范式） | [Soroswap 官网](https://soroswap.finance)<br>[soroswap/core 仓库](https://github.com/soroswap/core) | • **Factory**: `CA4HEQTL2WPEUYKYKCDOHCDNIV4QHNJ7EL4J4NQ6VADP7SYHVRYZ7AW2`<br>• **Router**: `CAG5LRYQ5JVEUI5TEID72EYOVX44TTUJT5BQR2J6J77FH65PCCFAJDDH`<br>• Pair Wasm Hash: `18051456816b66f12e773a56f77c5794fac1b1fb7ab6e22d4fad5a412770f73e` | `soroswap/core/public/mainnet.contracts.json` 实测抓取验证 |
| **Phoenix (Phoenix Hub)** | Soroban 多资产 AMM / 流动性池 | [Phoenix Hub 官网](https://phoenix-hub.io)<br>[Phoenix 统计 API](https://stats.phoenix-hub.io/api/pools) | 实测活跃池合约 ID：<br>• XLM-USDC Blend LP: `CBENABXP6C4C7WG6KB7JQOTDS5GIIXF3IX3PIYNZFCDZDWUHITO2HZ4S`<br>• PHO-USDC: `CCPPPTDWJIWXQUQ2CN64S5JYQ7GYWVZIT7YWUUTH75HKIZX53Z2CE3XI`<br>• XLM-EURx: `CB5QUVK5GS3IU23TMFZQ3P5J24YBBZP5PHUQAEJ2SP5K55PFTJRUQG2L` | DefiLlama 适配器 `projects/phoenix-hub/index.js` 及官方 API 实测 |
| **Aquarius (AQUA)** | 原生 SDEX 订单簿与 AMM 的流动性激励与治理层 | [Aquarius 官网](https://aqua.network)<br>[AquariusDeFi 仓库](https://github.com/AquariusDeFi) | • 官方代币: `AQUA:GA3AX4DFDI5FQ2SVYFTW2VMGQGIVJNDVHX6QIGWUDHAVLKHKYHPNTKMO`<br>• DAO 合约: `AquariusDeFi/dao-aquarius-soroban` | Horizon 资产接口与官方开源仓库 |

---

## 四、排序机制与官方来源

### 1. 入选定价（Surge Pricing 拥堵控制）
- **官方来源**：Stellar 官方文档 `docs/learn/fundamentals/fees-resource-limits-metering.mdx`。
- **机制**：
  - 当提交到一个账本的操作数量超过上限（经典交易为 1,000 个操作），或 Soroban 智能合约交易在 CPU 指令、只读/读写条目或 IO 字节等资源上发生竞争时，网络自动进入 **Surge Pricing**（突发拥堵定价模式）。
  - 在 Surge Pricing 下，网络按交易的有效基础出价（Inclusion Base Fee Bid）对交易进行优先级排序，高出价者优先入选账本。
  - **定价结算规则**：实行统一价格（Uniform Pricing），所有入选账本的交易仅需支付该账本集合中入选中选的**最低基础费率（Lowest winning bid）**，而非各自的最高出价。若存在出价相同的竞争交易导致容量超标，则在同费率交易中进行伪随机抽选。

### 2. 账本内执行排序（ApplyTxSorter - XOR 伪随机洗牌）与 MEV 边界证据
- **官方来源**：Stellar Core 源码 `stellar-core/src/herder/TxSetFrame.cpp`（第 183–198 行）及 `TxFeeComparator`。
- **机制**：
  - 一旦一个账本中的交易集合被共识选定，其**在账本内的实际执行顺序并不依赖出价高低，也不依赖提交时间先后**。
  - Stellar Core 通过 `ApplyTxSorter` 结构体对所有交易进行重排序，核心比较逻辑为：
    ```cpp
    // We want to XOR the tx hash with the set hash.
    // This way people can't predict the order that txs will be applied in
    lessThanXored(tx1->getFullHash(), tx2->getFullHash(), mSetHash)
    ```
  - 即将每笔交易的完整哈希与该交易集合的总哈希 `mSetHash` 做按位异或（XOR），再按异或结果升序执行。
- **对 MEV 边界的排序证据支持（有限证据原则）**：
  - 交易者在提交交易时**无法预知**最终的 `mSetHash`（它由当期账本所有入选交易和上一账本哈希共同决定）。
  - **基于排序证据的有限结论**：不应假设交易者可以通过提高基础出价（Inclusion Base Fee Bid）来确定性控制账本内的相对执行顺序（抢跑或尾随），同账本三明治套利受制于 XOR 洗牌后的相对位置不确定性。
  - **注意**：这仅表明账本内排序无法由出价确定控制，**不能得出“MEV 不可能”或“套利绝迹”的结论**。在实际链上环境中：
    1. **交易内原子套利（Single-tx Atomic Arbitrage）**：利用 `path_payment_strict_send` / `path_payment_strict_receive` 内建路由，套利者在单笔交易内自循环（`from == to`），买卖两端原子闭环，完全不受账本内相对排序影响；
    2. **跨账本状态套利（Cross-ledger Arb）**：监控账本 $N$ 状态漂移，在账本 $N+1$ 首批入选套利；
    3. **并发提交冲击**：套利者可向同一账本提交多笔交易或利用网络广播差异进行概率竞争。因此必须严格基于链上实测数据评估，而非基于理论断言 MEV 不可能。

---

## 五、公开 MEV / 套利统计

- **学术研究（一手文献）**：
  - Wang et al. (2022)《An Empirical Analysis of the Stellar Network》及 Pietrzak 等人在 SDEX 上的跨币种流动性研究明确指出，Stellar 协议内嵌的路径支付引擎原生充当了套利路由器的功能，做市商和套利机器人通过持续提交同币种自循环路径支付（`from == to`）来消除跨市场价差。
- **社区与论坛讨论（二手来源，已标注）**：
  - [二次文献/论坛] Stellar Developer Discord 与 Stellar Community Fund 研讨记录：开发者广泛共识确认，由于 XOR 洗牌机制，Stellar 不存在以太坊式基于优先级 gas 拍卖（PGA）的单区块三明治套利；主网上的 MEV 主要是经典 SDEX 订单簿价差套利和跨池套利。
  - [二次文献/市场统计] DeFiLlama 报送数据：Stellar 30 天 DEX 总成交量约为 $96.9M，24 小时成交量约为 $2.96M（其中以原生 SDEX 路径支付和 Protocol 18 AMM 为主，Soroswap 贡献百万美元级长尾）。

---

## 六、N-002 检测规则在 Stellar 上的可实现性与字段核验

### 1. 检测逻辑与口径映射（经 N001 审计修正）
N-000 与 N-002 要求：
> “XLM：Horizon 的 payments/operations：source==to 且同资产的 path_payment（received > sent 即为利润），另计失败交易费；Soroban AMM 的调用单独标注。”

**强制审计准则补充（N001_XLM_ACCOUNTING_AUDIT_CN.md）**：
1. **资产全等身份判别**：必须严格比对三元组 `(asset_type, asset_code, asset_issuer)`，不能仅比对 code 或 type。非 native 资产即使 code 相同，若 issuer 不同也绝非同资产；native 资产则为 `native:XLM:None`。
2. **精度与单位**：使用原始 `Decimal` 与整数 stroops（1 stroop = $10^{-7}$ 单位），严禁使用浮点数浮动比较。
3. **名义收益与全量原子套利界限**：单笔 path payment 中 `from == to` 且输出金额 > 输入金额仅代表该操作层面的**名义闭环收益（nominal path profit）**，不能直接断言为全交易净套利。必须保留同交易其他操作、effects、签名者、扣费账户（fee_account）与资产变动；若手续费为 XLM 而收益资产为 SHX/其他资产，绝不能跨币种直接相减；若存在费用赞助（sponsored fee，即 `fee_account != source_account`），成本归属须有控制关系证据。
4. **失败成本独立统计**：Horizon 的 `/payments` 即使带 `include_failed=true` 仅返回操作级状态，不能代表整网失败交易；必须在整账本维度请求 `/ledgers/{sequence}/transactions?include_failed=true` 获取全部失败交易扣费与状态，绝不能以候选集合中的 `failed_tx_in_candidates == 0` 推断失败成本为零。

### 2. 字段完备性核实

| 所需字段 | Horizon 接口位置 | 字段名 | 实测示例与格式 | 完备性与审计要求 |
|---|---|---|---|---|
| **交易哈希** | `/operations` 或 `/payments` | `transaction_hash` | `8012cbe46c14f30fb639b7dee16fbcc2d395c5a9308c2ea2ab7ed6f8d3266cfe` | 齐全 |
| **操作类型** | 同上 | `type` | `path_payment_strict_receive` / `path_payment_strict_send` | 齐全 |
| **转出/转入账户** | 同上 | `from`, `to` | `GC2IXXCFV5LN7YF7...` (当 `from == to` 记为自循环候选) | 齐全（名义自循环） |
| **转出资产全标识** | 同上 | `source_asset_type`, `source_asset_code`, `source_asset_issuer` | `native`, `XLM`, `None` 或三元组完整保留 | 齐全（必须包含 issuer） |
| **转入资产全标识** | 同上 | `asset_type`, `asset_code`, `asset_issuer` | `native`, `XLM`, `None` 或三元组完整保留 | 齐全（必须包含 issuer） |
| **支付成本 (Sent)** | 同上 | `source_amount` | `0.0049715` (原始字符串解析为 Decimal，换算为 49,715 stroops) | 齐全（整数 stroop） |
| **获得收益 (Received)** | 同上 | `amount` | `0.0050228` (原始字符串解析为 Decimal，换算为 50,228 stroops) | 齐全（整数 stroop） |
| **套利路径** | 同上 | `path` | 数组格式，包含各跳中间资产代码与发行方 | 齐全 |
| **手续费成本** | `/transactions/{hash}` | `fee_charged` | `100` (stroops, 1 stroop = 1e-7 XLM) | 齐全 |
| **扣费账户与出资账户** | 同上 | `fee_account`, `source_account` | `fee_account: GCFFF5...`, `source_account: GCFFF5...` | 齐全（核验是否 sponsored fee） |
| **执行成败** | 同上及整账本交易列表 | `successful` | `true` / `false`（整账本级独立统计失败费） | 齐全 |
| **Soroban 调用标记** | `/operations` | `type: invoke_host_function` | `type_i: 24`，可单独过滤并识别 DEX 合约 ID | 齐全（未捕获则标 UNKNOWN） |

### 3. 实测链上路径支付自循环候选样例（真实捕获核验）
在桌面核验中，通过对账本 64855530 抓取，捕获一笔符合名义自循环条件的路径支付候选：
- **交易哈希**：`8012cbe46c14f30fb639b7dee16fbcc2d395c5a9308c2ea2ab7ed6f8d3266cfe`
- **操作 ID**：`278552380314775553`
- **账本序列**：`64855530`（UTC 时间：2026-10-09T16:30:32Z）
- **扣费/签名账户**：`GCFFF5KMMQDHRSM5EX4B4VUXYZFKRE64VCVXQ4BKDZ3GSLY36HI4VUGW`
- **操作账户**：`from == to == GC2IXXCFV5LN7YF732GZ353J22F3G2BZWUM4U4BCSF2WYGTW4QIX2X7M`
- **资产全标识**：源与目标均为 `native:XLM:None`，中间跳经过 3 个中间资产（`Vol`、`AILS`、`AFR`）
- **投入 (sent)**：`49,715 stroops` (`0.0049715 XLM`)
- **产出 (received)**：`50,228 stroops` (`0.0050228 XLM`)
- **名义路径毛差额**：`+513 stroops` (`+0.0000513 XLM`)
- **手续费**：`100 stroops` (`fee_account` 为 `GCFFF5...`，与 `from` 账户不同，存在赞助费或代理出资特征)
- **审计评注**：该笔确系成功的真实链上自循环路径支付，且名义差额为正；但因扣费账户与操作账户分离，且缺少对整笔交易全部操作及同账户余额净变化的链上状态证据，按照第一性原理与严谨会计准则，仅定性为**正名义收益路径支付候选（is_profitable_nominal = true）**，不随意下发最终净套利结论。

---

## 七、公开数据采集配方与限制策略（N-002 Recipe 修正版）

### 1. 采集流程与抽样设计
1. **端点选取**：使用 `https://horizon.stellar.lobstr.co/`。所有请求共享限额节流。
2. **24 小时 UTC 边界精准冻结**：
   - 绝不使用固定的 17,280 常数估算；
   - 通过 HTTP 查询当前最新账本 $L_{end}$（记录 `closed_at` $T_{end}$）；
   - 计算目标起始时间 $T_{target\_start} = T_{end} - 86,400\text{s}$；
   - 对账本序列进行对分/二分探测（binary search），冻结满足 `closed_at >= T_target_start` 的精确边界账本 $L_{start}$。
3. **整账本抽样与已知纳入概率**：
   - 在已冻结的 $[L_{start}, L_{end}]$ 闭区间内，进行等间距分层随机抽样（Stratified Uniform Sampling）选取整账本序列；
   - 记录抽样设计与每个账本的已知纳入概率 $P(L_i)$；
   - 对选中的每个账本 $L_i$，完整抓取其全部分页数据（而非在随机游标后截断 50 条）：
     - `/ledgers/{sequence}/transactions?include_failed=true&limit=200`（含翻页）；
     - `/ledgers/{sequence}/payments?include_failed=true&limit=200`（含翻页）；
   - 严格限定数据归属于被选账本并对交易哈希做全局去重。
4. **运行隔离与元数据凭证**：
   - 为每次运行分配唯一的 `run_id` 与带时间戳的独立运行子目录（`runs/run_<timestamp>_<run_id>/`）；
   - 严禁覆盖或删除历史 smoke 测试（3 点样本）和先前的部分运行文件；
   - 每次 HTTP 请求均在 `manifest.json` 中记录 URL、方法、状态码、延迟 (ms)、时间戳及响应体 SHA256；
   - 原始响应体经 gzip 压缩封存，不留未关闭的流。
5. **频率、时间与存储硬约束**：
   - 请求间隔：固定休眠 $\ge 2.0$ 秒（保证 $\le 0.5\text{ rps}$）；
   - 遭遇 HTTP 429 实行指数退避，禁止切换 IP 规避；
   - 截止时间：继承初始启动截止时间 `2026-10-09 20:36:35Z`，超时前安全退出；
   - 存储空间：整链数据严格控制在 $\le 2\text{ GB}$ 限制内。

