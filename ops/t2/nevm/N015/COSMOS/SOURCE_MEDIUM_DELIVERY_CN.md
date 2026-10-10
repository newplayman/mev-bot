# N015-COSMOS 交付说明 (DELIVERY_CN.md)

## 1. 任务基本信息
- 分支：`nevm/n015-cosmos`
- 工作目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-cosmos`
- 模式：只读普查（无交易、无私钥、无RPC写入、无脱管后台任务、无子代理）
- 数据存储：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/COSMOS/20261010T204320Z` (总大小 < 1MB)

## 2. 交付产物与验证命令
- 普查主执行脚本：`tools/onchain_research/n015_cosmos_census.py`
- 3笔关键样本独立验证断言脚本：`tools/onchain_research/n015_verify_samples.py`
  - 运行命令：`python3 tools/onchain_research/n015_verify_samples.py`
  - 实际执行输出：
    ```
    Running independent verification of 3 samples...
    Sample 1 (4F867DC0B272941B) PASS: Exact 3-hop cycle, net A = +12,867 uusdc, intermediate assets net = 0
    Sample 2 (451094AC2F3D627F) PASS: Wasm contract 3-hop cycle, flash loan borrowing repaid, net +7,925 uusdc
    Sample 3 (6DC2F4251D927E9D) PASS: Failed 4-hop cyclic arb, code 7 slippage revert, 122,200 uosmo fee burned
    ALL 3 SAMPLES VERIFIED WITH EXIT CODE 0.
    ```
- 结构化数字报告：`ops/t2/nevm/N015/COSMOS/RESULT.json`
- 拟新增总表行：`ops/t2/nevm/N015/COSMOS/PROPOSED_ROW.json`
- 核心中文报告：`docs/onchain-research/nevm/N015_COSMOS_CN.md` (26行，<=40行限制)

## 3. 覆盖与限制总结
- **Osmosis**：冻结窗口高度 `72286275`..`72288980`（2,706块），抽样40块。协议内ProtoRev回溯套利占主导（样本14次），外部3/4跳循环套利被Skip Auction打包与高失败率竞价覆盖；我方可达净额UNKNOWN。
- **Injective**：冻结窗口高度 `186728385`..`186734410`（6,026块），抽样40块。链上架构为频繁批量拍卖CLOB，原子循环AMM套利判据DEGENERATE（检出为0）；主要为做市商批量订单维护与跨链异步套利。
- **裁决建议**：两链均建议为「低成本待命（一级裁决建议）」，维持零成本免鉴权观察，不作执行投入。
