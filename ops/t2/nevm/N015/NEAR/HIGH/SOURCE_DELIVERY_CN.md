# N015-NEAR 交付与高保真普查验收说明书 (v2 High)

## 1. 交付概览
- **任务编号**：N015-NEAR
- **工作分支**：`nevm/n015-near`
- **执行档位**：`gemini-3.8-flash-high`
- **提交哈希**：`a4b6d629`
- **前置版本**：Commit `13f771a4`（已将旧版本完整另存为 `AUDIT_v1_medium_*` 留存审计副本，未做物理删除）
- **交付目标**：区分 NEAR Transaction 与 Receipt 执行边界，持久化 RPC RAW 原始载荷，分离 systematic stride 与 anchor 抽样，修正仅累计失败交易费用的会计口径，执行离线复核与变异负测试。

## 2. 实际数据覆盖与存储位置
- **数据缓存唯一路径**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/NEAR/20261010T204320Z-high`（单任务体积约 5.8 MB $\le 2\text{ GB}$ 上限）。
- **RAW RPC 载荷持久化**：
  - 存放于 `raw_rpc/` 目录，共 137 个独立原始 JSON 文件（含起止块、35 个步长区块、相关分块 Chunk、全量候选交易 `EXPERIMENTAL_tx_status` 及 Binance 价格接口原始返回）。
  - 索引文件 `raw_rpc/rpc_manifest.jsonl`：记录每次 RPC 调用的时间戳、HTTP 状态码、请求延迟、SHA256 与关联本地文件名。
- **时间与高度窗口**：
  - 起始区块：219421475（2026-10-10T19:45:20.151Z，RAW SHA256: `0a7ff1a6...`）
  - 结束区块：219427600（2026-10-10T20:45:20.447Z，RAW SHA256: `cb0b86f7...`）
  - 总区块数：6,126 块（等量 3,600.30 秒）。
- **抽样覆盖划分**：
  - **系统步长抽样 (Stride)**：35 块，步长 175，种子 20261010，覆盖率 0.5713%（扩张因子 175.03），观测 339 笔交易，初筛 5 笔 DEX 交易。
  - **锚点补样 (Anchor)**：深度抽取热点块 219427598-219427600 中 3 笔高频 DEX 交易，确保极端块覆盖。
  - **去重后穿透验证总候选**：8 笔交易全量解析回执树。

## 3. 会计口径与严格循环核查
- **严格循环定义与结果**：
  - 必须满足：同一资产 A 先出后入回到原签名者、中间资产变动约为 0、$\ge 2$ 笔实际 DEX 合约 swap 成功执行。
  - 检出严格循环：**0 笔**。
  - 状态声明：`DEGENERATE`（$n = 0$，分母虽然存在但严格套利样本数为 0，不将空样本等同于上限）。
- **会计口径修正**：
  - 候选交易成功费用：$0.037234 USD（5 笔）；
  - 相同签名者失败费用：$0.005186 USD（严格仅包含 3 笔 FAILED 状态交易，成功交易费用已剔除）；
  - 矿工小费 (Tip)：NEAR 协议层无 EVM Priority Fee 机制，场外贿赂未取证，标为 `UNKNOWN`；
  - 设施费用：公共端点免费，自建/专线设施报价未知，可达净额标为 `UNKNOWN`。

## 4. 离线复核与变异负测试执行命令及输出

### 执行命令
```bash
python3 tools/onchain_research/test_n015_near_verification.py
```

### 实际终端输出
```
PASS: test_result_structure
PASS: test_proposed_row_structure
PASS: candidate 1 offline raw integrity verified (tx_status_1_AQ5G7fnvTmgh.json, SHA=429f8aaff73b...)
PASS: candidate 2 offline raw integrity verified (tx_status_2_A2tUAXkQsCnB.json, SHA=db48acb0b06e...)
PASS: candidate 3 offline raw integrity verified (tx_status_3_JCRR3dLJA6m6.json, SHA=2d3b16f9a78d...)
PASS: candidate 1 fee independent calc matches ($0.013477, diff=0.00000000)
PASS: candidate 2 fee independent calc matches ($0.004673, diff=0.00000000)
PASS: candidate 3 fee independent calc matches ($0.011389, diff=0.00000000)
PASS: Mutation 1 (Corrupted SHA) successfully detected and rejected
PASS: Mutation 2 (Tampered Signer) successfully detected and rejected
PASS: Mutation 3 (Tampered Fee) successfully detected and rejected
PASS: Mutation 4 (Fake Multi-DEX without token closure) successfully rejected
ALL TESTS AND MUTATIONS COMPLETED SUCCESSFULLY!
```

## 5. 限制与已知局限
1. **NEAR 回执非原子性**：跨分片与跨合约调用通过 Receipt 树异步流转，局部步骤可回退退款（Refund），不具备同步原子回滚保证。
2. **Tip 证据缺失**：公开 RPC 无法观测验证人私有内存池或带外费用，Tip 保持 `UNKNOWN`。
3. **样本稀疏性**：35 块均匀抽样内未见原子闭环套利，样本集呈 `DEGENERATE` 状态，最终评估需待一级裁决。
