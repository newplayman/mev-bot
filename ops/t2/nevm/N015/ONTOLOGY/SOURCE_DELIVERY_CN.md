# N015-ONTOLOGY 普查交付报告

## 1. 任务概况与执行环境
- **网络**: Ontology 主网 (Native / NeoVM / WASM 智能合约体系，区别于 NEO；双代币 ONT / ONG 模型；OEP-4 代币标准)
- **分支**: `nevm/n015-ontology`
- **工作目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-ontology`
- **唯一缓存目录**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ONTOLOGY/20261011T001102Z` (实际占用 1.2MB <= 2GB 限制)
- **官方公共免 Key 端点**:
  - JSON-RPC (主): `http://dappnode1.ont.io:20336` (HTTP 200, 延迟 755.30ms, SHA256: `957c190f0c29...`)
  - JSON-RPC (备): `http://dappnode2.ont.io:20336`, `http://seed1.ont.io:20336`, `http://seed4.ont.io:20336`, `http://seed5.ont.io:20336`
  - EVM RPC (单列隔离): `https://dappnode1.ont.io:10339` (HTTP 200, 延迟 1055.60ms, SHA256: `280cf1c6fb14...`)
  - 官方浏览器: `https://explorer.ont.io`
  - 官方文档: `https://docs.ont.io`

## 2. 冻结窗口与覆盖率 (Frozen Window & Coverage)
- **时间范围**: UTC 2026-10-10T13:48:31+00:00 至 2026-10-10T14:48:11+00:00 (精确时长: 3580 秒)
- **区块高度范围**: 20911658 至 20911825 (共 168 个连续区块)
- **抽样策略**: 100.0% 全量无降采样普查 (样本数 = 168, 分母 = 168, 覆盖率 = 100.0%)
- **筛选交易总数**: 87 笔交易 (逐笔获取原生区块交易体及 `getsmartcodeevent` 执行事件，验证 State、GasConsumed、Notify)

## 3. 严格循环套利判据与结果
- **判据定义**: `state == 1` (HALT)，同一发起者资产 A 实际先付出又收回且毛利 `gross_in - gross_out > 0`，`>=2` 实际 DEX swap 调用，中间资产净变动 `<= 1` dust。
- **检出严格套利笔数**: 0 笔
- **判据退化声明**: `strict_empty_set_degenerate = True` (窗口内未发现 >=2 跳严格同代币闭合正收益套利循环，链上交易主要为单向转账、DID注册与治理事件)
- **动态拼装结论**: `STRICT_CANDIDATE_SET_EMPTY: Screened 87 transactions across 168 consecutive blocks in frozen window; 0 strict same-asset cycles proven; observed token events are unidirectional transfers/governance/DID calls; 0 failed transactions recorded; arbitrage yield is DEGENERATE/UNKNOWN.`

## 4. 核实候选与排除样本 (Candidate Proofs)
### 样本 1: Tx `853e5969614bbcbb0fda65ec48991cfd08354178bffd67d7ea0fcc4924658b4a` (高度: 20911658)
- 浏览器链接: [https://explorer.ont.io/transaction/853e5969614bbcbb0fda65ec48991cfd08354178bffd67d7ea0fcc4924658b4a](https://explorer.ont.io/transaction/853e5969614bbcbb0fda65ec48991cfd08354178bffd67d7ea0fcc4924658b4a)
- 原始事件文件: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ONTOLOGY/20261011T001102Z/event_853e5969614bbcbb0fda65ec48991cfd08354178bffd67d7ea0fcc4924658b4a.json`
- 原始响应 SHA256: `6fbbf1d4a008978012240584a5ee6626f16ca2da2cf57b91fa45fddf3ea1e5c5`
- 发起者 (Payer): `AbNHrhXT3gsDpNrkmAtsagLSuyzX19UQsn`
- 执行状态: `State=1` (成功) | 消耗 Gas: `10000000`
- 资产流动: 转出 ONG `10000000` (微单位 0.01 ONG)，转入 0
- 排除断言: `INSUFFICIENT_DEX_INTERACTIONS (dex_swaps=0, transfers=1)`

### 样本 2: Tx `91a93a735141dee045ccbe7ba694b82af859ac460eb16ca026ea296cd34912f2` (高度: 20911659)
- 浏览器链接: [https://explorer.ont.io/transaction/91a93a735141dee045ccbe7ba694b82af859ac460eb16ca026ea296cd34912f2](https://explorer.ont.io/transaction/91a93a735141dee045ccbe7ba694b82af859ac460eb16ca026ea296cd34912f2)
- 原始事件文件: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ONTOLOGY/20261011T001102Z/event_91a93a735141dee045ccbe7ba694b82af859ac460eb16ca026ea296cd34912f2.json`
- 原始响应 SHA256: `17d9715221a13cd78f5af7de3bcfd4f3d7c070c517f4ace7ab0d9503be2b2071`
- 发起者 (Payer): `AbNHrhXT3gsDpNrkmAtsagLSuyzX19UQsn`
- 执行状态: `State=1` (成功) | 消耗 Gas: `10000000`
- 资产流动: 转出 ONG `10000000` (微单位 0.01 ONG)，转入 0
- 排除断言: `INSUFFICIENT_DEX_INTERACTIONS (dex_swaps=0, transfers=1)`

### 样本 3: Tx `f0f8ecff0d67ef443c236806c587449f887df26b1ad5f1842b2b8a5dc2634c60` (高度: 20911663)
- 浏览器链接: [https://explorer.ont.io/transaction/f0f8ecff0d67ef443c236806c587449f887df26b1ad5f1842b2b8a5dc2634c60](https://explorer.ont.io/transaction/f0f8ecff0d67ef443c236806c587449f887df26b1ad5f1842b2b8a5dc2634c60)
- 原始事件文件: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ONTOLOGY/20261011T001102Z/event_f0f8ecff0d67ef443c236806c587449f887df26b1ad5f1842b2b8a5dc2634c60.json`
- 原始响应 SHA256: `a5b3f305063c9388872fd5be6485d77a985edfd562477b5e1675e614ef0101e7`
- 发起者 (Payer): `AWeXrH1LrJ53TCRLeZjmG9yRSnTNMg4e8P`
- 执行状态: `State=1` (成功) | 消耗 Gas: `10000000`
- 资产流动: 转出 ONG `10000000` (微单位 0.01 ONG)，转入 0
- 排除断言: `INSUFFICIENT_DEX_INTERACTIONS (dex_swaps=0, transfers=1)`

### 样本 4: Tx `7ec07bf35466f1545ad89d8faa700dbf8768fc791fe055999743b0281e9ede7b` (高度: 20911668)
- 浏览器链接: [https://explorer.ont.io/transaction/7ec07bf35466f1545ad89d8faa700dbf8768fc791fe055999743b0281e9ede7b](https://explorer.ont.io/transaction/7ec07bf35466f1545ad89d8faa700dbf8768fc791fe055999743b0281e9ede7b)
- 原始事件文件: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ONTOLOGY/20261011T001102Z/event_7ec07bf35466f1545ad89d8faa700dbf8768fc791fe055999743b0281e9ede7b.json`
- 原始响应 SHA256: `169d5d7bf4bd7dcf91486cb2bd0cf00fef0758cf3bfdb1caa52a46086fc1b3ac`
- 发起者 (Payer): `ASJcwrjTWXttn5ncGa8Rnpp3GXbdJ56rMh`
- 执行状态: `State=1` (成功) | 消耗 Gas: `10000000`
- 资产流动: 转出 ONG `10000000` (微单位 0.01 ONG)，转入 0
- 排除断言: `INSUFFICIENT_DEX_INTERACTIONS (dex_swaps=0, transfers=1)`

## 5. 会计核算与日化外推公式
- **日化推算公式**: `Daily Extrapolated USD = (Window Net USD / (Window Seconds / 86400)) * (1 / Sampling Rate)`
- **数值换算**: 无法折算，原因是严格闭合循环候选集为空且无权威窗口内交易对现货兑换证明，相关净额及毛利记为 `UNKNOWN`。

## 6. 测试命令与实际输出
- **命令**: `python3 -m unittest tools/onchain_research/n015_ontology_test.py`
- **实际输出**:
```
......
----------------------------------------------------------------------
Ran 6 tests in 0.000s

OK
```

## 7. 建议与限制
- **建议**: **待一级裁决**
- **理由与限制**: 官方免 key JSON-RPC 历史接口可用且响应稳定（~700ms）；当前时间段 1 小时 168 个区块仅 87 笔交易，DEX 交易活跃度低，样本内未见严格同代币闭合套利；后续若需监测需长周期接入或部署私有归档节点。
