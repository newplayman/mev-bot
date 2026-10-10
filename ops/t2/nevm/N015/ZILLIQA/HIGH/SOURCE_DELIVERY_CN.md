# N015-ZILLIQA 交付说明与高保真普查验收报告

### 1. 范围与架构 (Scope & Architecture)
- 交付提交：`c2c382e9`；分支 `nevm/n015-zilliqa`；工作区清洁。
- 观测窗口：区块 37831802 至 37835085（跨度 3283 块，时长 3595.83 秒，2026-10-10T22:25:09Z ~ 2026-10-10T23:25:05Z）。
- 官方源与端点：`https://dev.zilliqa.com/zilliqa2/endpoints/`；EVM Chain ID 32769 (`0x8001`)，Network ID 1；只读 RPC `https://api.zilliqa.com`（免 Key）。
- 双域架构：Scilla（Schnorr/SHA256/50 gas）与 EVM（ECDSA/Keccak256/21000 gas/最低 4761.9048 Gwei）执行域严格隔离，无跨域同步原子组合。

### 2. 原始载荷与延迟实测 (Raw SHA & Latency Metrics)
- 缓存复核：34 个文件共 16485 字节（差值 0 字节）；17 次请求实测延迟 min=836.82ms, max=2047.37ms, mean=1382.60ms, median=1041.55ms。
- 关键 3raw 哈希与实测延迟（差值 0.000000）：
  - `eth_chainId`: SHA256 `24b2f5668d6ba042437dea6574df511c9f6be4ad04f4da81cd6fb3e0564619f5`，延迟 1928.54ms
  - `GetTxBlock_blk_37835085`: SHA256 `58863ca3dad1962df320d7093fe47863924ca65f1ec3252f00947c0b90eb1510`，延迟 956.84ms
  - `GetBlockchainInfo`: SHA256 `e460c2fd6ef1f37d0c434a1382f4a6a91f17ef7ccbaf4c4b25ca777d1e9be187`，延迟 884.37ms

### 3. 会计口径、判据退化与 UNKNOWN 披露
- 抽样与退化：12 块等距抽样观测交易数 n = 0 < 3，DEX 成交证明数 0 < 2，判据变量显式计算为 `DEGENERATE` 排除出总裁决；空块抽样不外推全网为零。
- 会计分列：毛利、Gas/原生手续费、同 Actor 失败费、矿工 Tip 均标为 `UNKNOWN`；无法折算 USD，原因是窗口内无价格喂价且无有效交易。
- 投影公式：日化净额与覆盖比均标为 `UNKNOWN`（公式：覆盖比 = 可达日净利 / 设施日成本；分子与分母缺证，无法折算）。

### 4. 离线复核与变异测试命令及输出
- 执行命令：`python3 tools/onchain_research/n015_zilliqa_verify.py`
- 实际输出摘要：
```text
PASS RAW3: GetBlockchainInfo (884.37ms, diff=0), GetTxBlock_37835085 (956.84ms, diff=0), eth_chainId (1928.54ms, diff=0)
PASS Cache Files: 34 files verified, total_bytes=16485 bytes (diff=0); Latency median=1041.55ms
PASS Synthetic Tests: Positive=True; 5 Counterexamples (Dust, Actor, Owner, Net, Count) all False
Criterion Status: DEGENERATE | Recommendation: STANDBY
```

### 5. 研究建议与交付文件
- 三档建议：低成本待命（`STANDBY`，研究建议，待一级裁决）；公共 API 免费，暂无执行收益证据，亦不因零收益关闭。
- 交付清单：`RESULT.json`、`PROPOSED_ROW.json`、`DELIVERY_CN.md`、`docs/onchain-research/nevm/N015_ZILLIQA_CN.md`、`tools/onchain_research/n015_zilliqa_verify.py`。
