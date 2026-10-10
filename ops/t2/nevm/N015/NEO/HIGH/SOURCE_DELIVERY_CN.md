# N015-NEO 普查交付报告 (Gemini 3.8 Flash High 执行修补)

## 1. 任务概况与执行环境
- **Commit SHA**: `266c0ed220f62c3072f19dced64cf346f8d2cdfe` (分支: `nevm/n015-neo`)
- **Git Status**: Clean (严格仅提交本任务指定路径，未污染他线与N003)
- **网络**: Neo N3 主网 (NeoVM 虚拟机，NEP-17 代币标准，NEP-11 NFT 标准，NEO/GAS 双原生代币模型)
- **分支**: `nevm/n015-neo`
- **工作目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-neo`
- **唯一缓存目录**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z-high`
- **免鉴权端点**: `http://seed1.neo.org:10332` (速率限制 <= 0.5rps，完整原始响应 SHA256 存证)

## 2. 采样覆盖率与窗口边界
- **时间范围**: UTC 2026-10-10T21:07:17.297Z 至 2026-10-10T22:07:14.738Z (3597.441 秒)
- **区块范围**: 13947191 至 13948340 (共 1150 块)
- **抽样参数**: 种子 Seed=42, 采样块数=75, 分母=1150, 覆盖率=6.52%
- **审查交易数**: 共 42 笔真实链上交易，全部获取完整 ApplicationLog

## 3. 证据修复与严格套利判据
- **证据修复说明**:
  1. 彻底废除原分析脚本中由 Transfer 数量除以 2 假定 DEX 次数的不实推导；必须具备官方 DEX pool/router 身份与实际成交证明；
  2. 严格区分 NEP-11 (NFT，参数含 tokenId) 与 NEP-17 (同质化代币)，NFT 单向转移不得混淆为代币套利；
  3. 严格区分交易 Sender 与资产 Owner，防范 sender != owner 风险，核验资金实际所有者 gross 出入；
  4. 绝不将空检测集篡改为总体 0 或收益上界，严格标明 DEGENERATE 退化状态。
- **严格循环检出笔数**: 0 笔
- **退化状态声明**: `strict_empty_set_degenerate=True`
- **动态结论**: `STRICT_CANDIDATE_SET_EMPTY: Screened 42 transactions across 75 sampled blocks in frozen window; 0 strict same-asset cycles proven; observed token events are NEP-11 NFT transfers or oracle/game calls; arbitrage yield is DEGENERATE/UNKNOWN.`

## 4. 真实样本实核存证 (至少 3 笔 Raw Candidate 证据链)
### 交易 Hash: `0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e` (高度: 13947326)
- **Dora 浏览器**: [https://dora.coz.io/transaction/neo3/mainnet/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e](https://dora.coz.io/transaction/neo3/mainnet/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e)
- **Neotube 浏览器**: [https://neotube.io/transaction/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e](https://neotube.io/transaction/0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e)
- **原始 AppLog 路径**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z-high/applog_0x86367a8c5aa78d3ab555805619f3d4894645fb96eb4cd5f6a3506314e133253e.json`
- **原始响应 SHA256**: `4b259523ee37344e88fa87cfa29104c7d192aee9a7e86110b9707e639e25ca05`
- **Sender**: `NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d` (Signers: `[{'account': '0xd4fdd55cb48e94708e1ded76c293b785ba2be875', 'scopes': 'CalledByEntry'}]`)
- **VM 执行状态**: `HALT` | SysFee=0.023130 GAS, NetFee=0.000388 GAS, TotalFee=0.023518 GAS, GasConsumed=2313020
- **事件类型统计**: NEP-17 Transfers=0, NEP-11 Transfers=1, DEX Proofs=0
- **Sender 资金流向**: Out={}, In={}
- **Owner 实际流向**: `{"NT79q782Bj4GNv8SwP23ARRTDNjQUsQq8U": {"out": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}, "in": {}}, "NPiwNPA7KNi7YpRy2VoyqNccg13xduKhkF": {"out": {}, "in": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}}}`
- **排除核验断言**: `NEP11_NFT_TRANSFER_EXCLUDED (Contract 0x341cbe084b3b15fccf15064c7b7790f5f0f659d2, token_id=['Xg8='], NFT transfer is non-fungible asset and not DEX token swap; sender != owner: from=NT79q782Bj4GNv8SwP23ARRTDNjQUsQq8U, to=NPiwNPA7KNi7YpRy2VoyqNccg13xduKhkF, sender gross out/in=0)`

### 交易 Hash: `0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f` (高度: 13947380)
- **Dora 浏览器**: [https://dora.coz.io/transaction/neo3/mainnet/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f](https://dora.coz.io/transaction/neo3/mainnet/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f)
- **Neotube 浏览器**: [https://neotube.io/transaction/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f](https://neotube.io/transaction/0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f)
- **原始 AppLog 路径**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z-high/applog_0x9fcf52ca6498a16d4d503bff86d84c9f504a4bd672bebd8e1e1d532f3ec85b2f.json`
- **原始响应 SHA256**: `9eee67093a74631367929f0cd3d811178eccde503821b3db4d3bdf5bd431f875`
- **Sender**: `NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d` (Signers: `[{'account': '0xd4fdd55cb48e94708e1ded76c293b785ba2be875', 'scopes': 'CalledByEntry'}]`)
- **VM 执行状态**: `HALT` | SysFee=0.023130 GAS, NetFee=0.000388 GAS, TotalFee=0.023518 GAS, GasConsumed=2313020
- **事件类型统计**: NEP-17 Transfers=0, NEP-11 Transfers=1, DEX Proofs=0
- **Sender 资金流向**: Out={}, In={}
- **Owner 实际流向**: `{"NbuNSzL4KpALCVJ5Z8YnYWqwSoMQSuJQaW": {"out": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}, "in": {}}, "NNv7D4GNqnVuqXkiUE2JWptzvVqiD5pSym": {"out": {}, "in": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}}}`
- **排除核验断言**: `NEP11_NFT_TRANSFER_EXCLUDED (Contract 0x341cbe084b3b15fccf15064c7b7790f5f0f659d2, token_id=['Jw8='], NFT transfer is non-fungible asset and not DEX token swap; sender != owner: from=NbuNSzL4KpALCVJ5Z8YnYWqwSoMQSuJQaW, to=NNv7D4GNqnVuqXkiUE2JWptzvVqiD5pSym, sender gross out/in=0)`

### 交易 Hash: `0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e` (高度: 13947969)
- **Dora 浏览器**: [https://dora.coz.io/transaction/neo3/mainnet/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e](https://dora.coz.io/transaction/neo3/mainnet/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e)
- **Neotube 浏览器**: [https://neotube.io/transaction/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e](https://neotube.io/transaction/0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e)
- **原始 AppLog 路径**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z-high/applog_0xaeb5762e3d293671d717ee12f73bcd8d296a5c2b8f3ac24d39e96e9c2bdd617e.json`
- **原始响应 SHA256**: `c41078f23c8fe2131b689189f7051fcd901fd6191237c06825bda1ed79416d00`
- **Sender**: `NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d` (Signers: `[{'account': '0xd4fdd55cb48e94708e1ded76c293b785ba2be875', 'scopes': 'CalledByEntry'}]`)
- **VM 执行状态**: `HALT` | SysFee=0.023130 GAS, NetFee=0.000388 GAS, TotalFee=0.023518 GAS, GasConsumed=2313020
- **事件类型统计**: NEP-17 Transfers=0, NEP-11 Transfers=1, DEX Proofs=0
- **Sender 资金流向**: Out={}, In={}
- **Owner 实际流向**: `{"NThTg64EmEEGt4eiYRhxFaEhuUsrusVdoV": {"out": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}, "in": {}}, "NUyAzAP3VHb3G7srXwvWCQ9Qq6MTweFbzS": {"out": {}, "in": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}}}`
- **排除核验断言**: `NEP11_NFT_TRANSFER_EXCLUDED (Contract 0x341cbe084b3b15fccf15064c7b7790f5f0f659d2, token_id=['+g8='], NFT transfer is non-fungible asset and not DEX token swap; sender != owner: from=NThTg64EmEEGt4eiYRhxFaEhuUsrusVdoV, to=NUyAzAP3VHb3G7srXwvWCQ9Qq6MTweFbzS, sender gross out/in=0)`

### 交易 Hash: `0xbd1073747188cb61949812465af2018b58de9f6777b9fceb3cebd346a9addef1` (高度: 13948056)
- **Dora 浏览器**: [https://dora.coz.io/transaction/neo3/mainnet/0xbd1073747188cb61949812465af2018b58de9f6777b9fceb3cebd346a9addef1](https://dora.coz.io/transaction/neo3/mainnet/0xbd1073747188cb61949812465af2018b58de9f6777b9fceb3cebd346a9addef1)
- **Neotube 浏览器**: [https://neotube.io/transaction/0xbd1073747188cb61949812465af2018b58de9f6777b9fceb3cebd346a9addef1](https://neotube.io/transaction/0xbd1073747188cb61949812465af2018b58de9f6777b9fceb3cebd346a9addef1)
- **原始 AppLog 路径**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEO/20261010T220625Z-high/applog_0xbd1073747188cb61949812465af2018b58de9f6777b9fceb3cebd346a9addef1.json`
- **原始响应 SHA256**: `871bd3b4f7447cd76fc70d39e5aacab6ab3c7ad2eca41133bdde9cd62502cf57`
- **Sender**: `NWfQNiCVdiZP9qWJCfkyDck4qtPrS2xu5d` (Signers: `[{'account': '0xd4fdd55cb48e94708e1ded76c293b785ba2be875', 'scopes': 'CalledByEntry'}]`)
- **VM 执行状态**: `HALT` | SysFee=0.023130 GAS, NetFee=0.000388 GAS, TotalFee=0.023518 GAS, GasConsumed=2313020
- **事件类型统计**: NEP-17 Transfers=0, NEP-11 Transfers=1, DEX Proofs=0
- **Sender 资金流向**: Out={}, In={}
- **Owner 实际流向**: `{"NhaSpGseactCSoSwDKjKwirWg2PEcLYEFM": {"out": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}, "in": {}}, "NS8UsRLpx7xemMSpL1J9r8w963NhLkJPSf": {"out": {}, "in": {"0x341cbe084b3b15fccf15064c7b7790f5f0f659d2": 1}}}`
- **排除核验断言**: `NEP11_NFT_TRANSFER_EXCLUDED (Contract 0x341cbe084b3b15fccf15064c7b7790f5f0f659d2, token_id=['6w8='], NFT transfer is non-fungible asset and not DEX token swap; sender != owner: from=NhaSpGseactCSoSwDKjKwirWg2PEcLYEFM, to=NS8UsRLpx7xemMSpL1J9r8w963NhLkJPSf, sender gross out/in=0)`

## 5. 会计核算与推算公式
- **日化推算公式**: `Daily Extrapolated USD = (Window Net USD / (Window Seconds / 86400)) * (1 / Sampling Rate)`
- **会计指标**: 由于本窗口严格循环样本为 0 且无已验证闭环代币对，定价映射无真实来源，毛利、GAS 成本及净利均保持 `UNKNOWN`，不粉饰数据。

## 6. 裁决建议
- **建议**: **待一级裁决**
- **依据**: 基础设施可达性良好（公共 RPC 免鉴权且完整提供 ApplicationLogs），但抽样窗口内未发现严格同代币正收益闭环套利，需一级裁决评估长周期监听或专用节点策略。

## 7. 执行命令与生产实录验证
### (1) 分析程序执行
```bash
python3 tools/onchain_research/n015_neo_analyzer.py
```
实际输出:
```text
Analysis completed.
Total screened txs: 42
Strict cycles proven: 0
Is degenerate: True
Wrote ops/t2/nevm/N015/NEO/RESULT.json
Wrote ops/t2/nevm/N015/NEO/PROPOSED_ROW.json
Wrote ops/t2/nevm/N015/NEO/DELIVERY_CN.md
Wrote docs/onchain-research/nevm/N015_NEO_CN.md
```

### (2) 生产路径测试用例执行
```bash
PYTHONPATH=. python3 tools/onchain_research/n015_neo_test.py -v
```
实际输出:
```text
test_address_derivation (__main__.TestNeoCensusProduction.test_address_derivation) ... ok
test_dex_proof_strictness (__main__.TestNeoCensusProduction.test_dex_proof_strictness) ... ok
test_nep11_vs_nep17_parsing (__main__.TestNeoCensusProduction.test_nep11_vs_nep17_parsing) ... ok
test_production_real_cache_screening (__main__.TestNeoCensusProduction.test_production_real_cache_screening) ... ok
test_result_json_and_candidate_integrity (__main__.TestNeoCensusProduction.test_result_json_and_candidate_integrity) ... ok
test_sender_vs_owner_separation (__main__.TestNeoCensusProduction.test_sender_vs_owner_separation) ... ok

Ran 6 tests in 0.005s

OK
```

### (3) 独立交付验收核查
```bash
python3 tools/onchain_research/n015_neo_verify.py
```
实际输出:
```text
=== 1. Checking Delivery Files Existence ===
[PASS] Found: ops/t2/nevm/N015/NEO/RESULT.json
[PASS] Found: ops/t2/nevm/N015/NEO/PROPOSED_ROW.json
[PASS] Found: ops/t2/nevm/N015/NEO/DELIVERY_CN.md
[PASS] Found: docs/onchain-research/nevm/N015_NEO_CN.md

=== 2. Checking N015_NEO_CN.md Line Count (Strictly <= 40 lines) ===
Report line count: 14
[PASS] Report lines (14) <= 40.

=== 3. Checking RESULT.json Integrity & Candidates ===
[PASS] Candidates count: 4 (>= 3 required)
[PASS] Candidate raw files & SHA verified.

=== 4. Checking PROPOSED_ROW.json Schema & Consistency ===
[PASS] PROPOSED_ROW.json schema and cross-consistency verified.

=== All Verifications Passed Successfully (Exit 0) ===
```

## 8. 限制说明与数据覆盖
- **实际覆盖率**: 采样覆盖率为 6.52% (75/1150 块)，发现 42 笔真实上链交易并完成 100% ApplicationLogs 下载审查；
- **网络与限额遵守**: 严格执行 <= 0.5rps 请求间隔 (>= 2.05s) 与指数退避，未触发 429，未换 IP；
- **安全边界**: 纯只读离线/免鉴权 RPC 分析，无任何私钥/签名/写入/钱包操作；
- **局限性**: 仅覆盖冻结 1 小时窗口，低频时段未能观测到高频 Flamingo 套利机器人的对冲交易；若要捕获长周期低频套利，需进一步提高采样密度或配置专用全节点。
