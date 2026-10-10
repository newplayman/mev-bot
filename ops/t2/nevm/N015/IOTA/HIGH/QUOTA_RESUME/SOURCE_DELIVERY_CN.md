# N015 IOTA 只读普查交付说明文档 (DELIVERY_CN)

## 1. 任务概述与环境
- **任务编号**：N015-IOTA
- **任务性质**：只读普查（Read-Only Census）
- **执行器**：Gemini 3.8 Flash (High)
- **目标网络**：IOTA Rebased Mainnet (Chain Identifier `6364aad5`)
- **执行架构**：Move 面向对象模型与可编程交易块 (ProgrammableTransaction / PTB)
- **公共免 Key 端点**：
  - Indexer RPC: `https://indexer.mainnet.iota.cafe` (`iotax_*` 扩展接口)
  - Fullnode RPC: `https://api.mainnet.iota.cafe` (`iota_*` 核心接口)
- **工作分支**：`nevm/n015-iota`
- **提交哈希 (Commit SHA)**：`ce46cd19`
- **工作目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-iota`

## 2. 冻结窗口与覆盖率
- **冻结窗口 Checkpoint 范围**：`202179121` 至 `202197042`
- **冻结时间戳 (UTC)**：`2026-10-10T22:03:24Z` 至 `2026-10-10T23:03:24Z`
- **窗口持续时长**：3600.0 秒（1小时整）
- **覆盖 Checkpoint 总数**：17,922 个
- **窗口内 PTB 交易总数**：5,864 笔
- **普查覆盖率**：100.0%（全量普查，非随机概率抽样，无截断）
- **数据采集请求数**：122 页原始 RPC 分页响应，每页均落盘并校验 SHA256

## 3. 速率控制与缓存合规
- **速率合规**：未知限额保守使用 `<= 0.5 rps`（单次请求间隔 `>= 2.05s`），具备 429 指数退避逻辑，全程无 429 报错，无多 IP 绕过。
- **免鉴权要求**：100% 使用官方公共端点，无注册账户，无 Alchemy key，无付费请求。
- **唯一缓存目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/IOTA/20261010T220037Z-quota-resume-high`
- **实际缓存占用**：38 MB（远低于 `<= 2 GB` 限制）。

## 4. 链上普查统计与会计核算
- **总 PTB 交易数**：5,864 笔
- **成功交易笔数**：5,864 笔（成功率 100.0%）
- **失败交易笔数**：0 笔（失败率 0.0%）
- **独立签名者 (Unique Senders)**：17 个
- **总消耗净 Gas**：11.448836 IOTA（11,448,836,000 raw gas units）
- **失败交易消耗 Gas**：0.0 IOTA
- **失败 Actor 聚合**：0 个遭遇失败的 Actor
- **链上行为特征**：
  - Pyth 预言机喂价：`pyth_lazer::parse_and_verify_le_ecdsa_update` (1,440 次)
  - 汇率定价：`cross_rate::price` / `cross_rate::update_price` (各 1,440 次)
  - 衍生品撮合与资金费：`v1::crank` (1,440 次)、`market_v2::stage_funding` (1,440 次)、`account::set_values_in_orders` (3,490 次)、`account::trade` (724 次)
  - 资产借贷与锚定：`anchor::borrow_assets` / `assets_bag::take_coin_balance` (各 117 次)
- **严格套利循环检测**：
  - 条件：同一资产 A 先付出又收回、>=2 实际 DEX swap 调用、中间资产净变动约 0。
  - 实测结果：`0` 笔。
  - 判据退化：检测集合为空，显式标注 `DEGENERATE: true`，严禁将空集外推为全网 0。
- **估值与日化**：
  - 窗口内链上无免假设法币定价，USD 毛利与净额如实保持 `UNKNOWN`。
  - 日化公式：`Daily_Gross = Window_Gross * (86400 / 3600) / Coverage_Ratio`，因样本为空，日化收益标 `UNKNOWN`。

## 5. 三笔候选/排除用例与独立断言实测

### 候选 1：预言机喂价与衍生品 Crank 撮合多调用
- **Digest**：`6y42eSTE26kcQ1GHvzWfu748LSGiANtuwwCPKsWTCTTu`
- **Checkpoint**：`202197038` (UTC 2026-10-10 23:03:23)
- **签名者**：`0xb04f6437c865b08a6851e2ea4b5aa2bedf960469acb459e3668648fd1d2a1901`
- **状态与 Gas**：success，消耗净 Gas 2,000,000 raw units (0.002 IOTA)
- **PTB 调用数**：5 步（Pyth 验证 + Cross Rate + Fixed18 + Crank + Stage Funding）
- **原始文件**：`raw_candidate_01_tx.json`
- **文件 SHA256**：`2b0032300da1f1a604a619fb7735d2a11a50596ded5833afb43c56092b3676fa`
- **来源页 SHA256**：`c44a4acb4f1f1191f7bd4e1dd5064bbf8a925b219f039b377da312cf02040277` (`raw_ptb_page_0005.json`)
- **浏览器链接**：[Explorer Link](https://explorer.iota.org/mainnet/txblock/6y42eSTE26kcQ1GHvzWfu748LSGiANtuwwCPKsWTCTTu)
- **排除原因**：链上衍生品协议预言机喂价与撮合，DEX AMM swap 数量为 0，无闭环同资产正差。

### 候选 2：订单参数配置单调用
- **Digest**：`A2sPHNGUzUjsjT3bBq8T7fpChCBgWKrT733vujeV2b6R`
- **Checkpoint**：`202197037` (UTC 2026-10-10 23:03:22)
- **签名者**：`0x25850069e350d35f5212a55f2018f13e9c4cfef20ede6010e27ff94b2a25539a`
- **状态与 Gas**：success，消耗净 Gas 2,000,000 raw units (0.002 IOTA)
- **PTB 调用数**：1 步（`account::set_values_in_orders`）
- **原始文件**：`raw_candidate_02_tx.json`
- **文件 SHA256**：`4389be78fe487913edacbdf74adc12f3371f64f46918d04f7f594eeda6efc056`
- **来源页 SHA256**：`c44a4acb4f1f1191f7bd4e1dd5064bbf8a925b219f039b377da312cf02040277` (`raw_ptb_page_0005.json`)
- **浏览器链接**：[Explorer Link](https://explorer.iota.org/mainnet/txblock/A2sPHNGUzUjsjT3bBq8T7fpChCBgWKrT733vujeV2b6R)
- **排除原因**：账户订单簿参数更新，无代币交换或资金出入，DEX swap 数量为 0。

### 候选 3：流动性 Anchor 借贷流转多调用
- **Digest**：`8SX4YniqWr4WQwxpBeDDdoLG52ugzJH7ByAR1ReZBHAp`
- **Checkpoint**：`202196874` (UTC 2026-10-10 23:02:50)
- **签名者**：`0x7b4a34f6a011794f0ecbe5e5beb96102d3eef6122eb929b9f50a8d757bfbdd67`
- **状态与 Gas**：success，消耗净 Gas 1,000,000 raw units (0.001 IOTA)
- **PTB 调用数**：7 步（`anchor::borrow_assets` -> `assets_bag` -> `coin` -> `anchor::return_assets_from_borrow` -> `anchor::transition`）
- **原始文件**：`raw_candidate_03_tx.json`
- **文件 SHA256**：`5447b7759873c3dad2981335ce036410cbcda314e0102a0626ee6d205f08d912`
- **来源页 SHA256**：`1416ef4e9cf20bb42d9e90ed6e0aaa3ef48add04a32e4b7156b1441c59d4b1d5` (`raw_ptb_page_0006.json`)
- **浏览器链接**：[Explorer Link](https://explorer.iota.org/mainnet/txblock/8SX4YniqWr4WQwxpBeDDdoLG52ugzJH7ByAR1ReZBHAp)
- **排除原因**：流动性 Anchor 模块借贷与返还管理，无 2 个以上 DEX swap 调用，不构成套利闭环。

### 测试验证命令与实际输出
运行命令：
```bash
python3 tools/onchain_research/n015_iota_verify.py
```
实际输出：
```
=== Starting N015-IOTA 3-Raw Candidate Assertions ===

--- Verifying Candidate 1: 6y42eSTE26kcQ1GHvzWfu748LSGiANtuwwCPKsWTCTTu ---
  [PASS] File SHA256 verified: 2b0032300da1f1a604a619fb7735d2a11a50596ded5833afb43c56092b3676fa
  [PASS] Source page verified: raw_ptb_page_0005.json (SHA256: c44a4acb4f1f1191...)
  [PASS] Sender verified: 0xb04f6437c865b08a6851e2ea4b5aa2bedf960469acb459e3668648fd1d2a1901
  [PASS] Status verified: success
  [PASS] Net Gas verified: 2000000 raw units (comp=2000000, stor=13072000, rebate=13072000)
  [PASS] PTB Commands count verified: 5
  [PASS] Strict DEX Swap count: 0 (Requires >= 2, actual 0 -> Exclusion affirmed: NO_DEX_SWAP_CALLS (PTB performs oracle verification pyth_lazer, cross_rate, fixed18, v1::crank, market_v2::stage_funding, 0 DEX AMM swaps))

--- Verifying Candidate 2: A2sPHNGUzUjsjT3bBq8T7fpChCBgWKrT733vujeV2b6R ---
  [PASS] File SHA256 verified: 4389be78fe487913edacbdf74adc12f3371f64f46918d04f7f594eeda6efc056
  [PASS] Source page verified: raw_ptb_page_0005.json (SHA256: c44a4acb4f1f1191...)
  [PASS] Sender verified: 0x25850069e350d35f5212a55f2018f13e9c4cfef20ede6010e27ff94b2a25539a
  [PASS] Status verified: success
  [PASS] Net Gas verified: 2000000 raw units (comp=2000000, stor=3549200, rebate=3549200)
  [PASS] PTB Commands count verified: 1
  [PASS] Strict DEX Swap count: 0 (Requires >= 2, actual 0 -> Exclusion affirmed: SINGLE_CALL_NON_SWAP (PTB performs account::set_values_in_orders, orderbook parameter update without token swaps))

--- Verifying Candidate 3: 8SX4YniqWr4WQwxpBeDDdoLG52ugzJH7ByAR1ReZBHAp ---
  [PASS] File SHA256 verified: 5447b7759873c3dad2981335ce036410cbcda314e0102a0626ee6d205f08d912
  [PASS] Source page verified: raw_ptb_page_0006.json (SHA256: 1416ef4e9cf20bb4...)
  [PASS] Sender verified: 0x7b4a34f6a011794f0ecbe5e5beb96102d3eef6122eb929b9f50a8d757bfbdd67
  [PASS] Status verified: success
  [PASS] Net Gas verified: 1000000 raw units (comp=1000000, stor=6619600, rebate=6619600)
  [PASS] PTB Commands count verified: 7
  [PASS] Strict DEX Swap count: 0 (Requires >= 2, actual 0 -> Exclusion affirmed: BRIDGE_ANCHOR_BORROW_FLOW (PTB calls anchor::borrow_assets / assets_bag / return_assets_from_borrow, liquidity management with 0 DEX swap pairs))

=======================================================
ALL 3 CANDIDATE VERIFICATION ASSERTIONS PASSED (100%)
=======================================================
```
退出码：0。

## 6. 决策建议与策略
- **建议**：低成本待命（研究建议，待一级裁决）。
- **依据**：IOTA Rebased Move L1 当前链上活动主要由中心化预言机/做市机器人的衍生品曲轴撮合与资金费划转主导，暂无活跃的现货流动性池跨池套利机会。基础设施完全免费可达，但暂无执行收益证据。
