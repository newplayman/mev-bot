# N015-FLOW 交付文档

## 1. 任务概述
本任务执行 Flow 链只读普查，明确区分 Flow 生态中的 Cadence 资源层与 Flow EVM 兼容层，不使用任何私钥/签名/付费 API/Alchemy key。

- **工作区路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-flow`
- **独立分支**: `nevm/n015-flow`
- **Commit SHA**: `ea5e3772ac11d068ea4e274ce5ba4c41bca532f1` (初始提交)
- **数据缓存目录**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/FLOW/20261010T214602Z` (实际占用约 1.0 MB，远低于 2GB 上限)

## 2. 冻结窗口与端点验证
- **冻结时间窗口**: UTC 2026-10-10T20:45:00Z 至 2026-10-10T21:45:01Z (3601s)
- **Flow EVM 范围**: 区块 81346465 至 81350965 (4501 个区块，平均出块时间 0.80s)
- **Flow Cadence 范围**: 高度 167351627 至 167356126 (4500 个高度，平均出块时间 0.80s)
- **端点**:
  - Flow EVM JSON-RPC: `https://mainnet.evm.nodes.onflow.org` (HTTP 200, 延迟 ~0.77s)
  - Flow Cadence Access REST API: `https://rest-mainnet.onflow.org/v1` (HTTP 200, 延迟 ~0.81s)

## 3. 数据覆盖与普查审计
- **Flow EVM 域**:
  - 全量普查 4501 个区块内的全部 ERC20 Transfer 日志（810 条，涉及 777 笔独立交易）。
  - 筛选出包含 >=2 条 Transfer 日志的多重转账候选共 21 笔，100% 逐笔解析 receipt 与代币出入流水。
  - 严格循环套利证明数量：0 笔（经检查均为单向 DEX Swap、流动性提供或普通转账）。
- **Flow Cadence 域**:
  - 均匀抽样 20 个高度（seed=42，分母 4499，覆盖率 0.44%），交易中包含系统/EVM 批次调用与原生 NFT/FT mint/transfer，未发现同 signer 原生 DEX 严格循环套利。

## 4. 判据退化说明与裁决建议
- 严格循环套利证明集为空（0 笔），触发 `DEGENERATE` 退化判定。
- 绝不把空检测集当作总体为 0 或上限，相关会计净额保持 `UNKNOWN`。
- 建议：`待一级裁决`。

## 5. 候选样本与排除断言 (>=3 笔真实交易)
1. `0x3f3e90ad85dc416875e288efe51b43e98968f3fe1a4faed3b6139fda88cc0c04`
   - Sender: `0x0000000000000000000000026a13ff48ae0b7fec`
   - 出流: 163701714 (`0x99af...`)，入流: 5e21 (`0xd3bf...`)
   - 排除理由: 单向 Uniswap v3 Swap，非同资产严格循环。
2. `0xbe4e7681c2d1a4bc5a60e4e6d001669c3d8cbe2c7a99ed5a9d68f3af601cdf0e`
   - Sender: `0x0000000000000000000000026a13ff48ae0b7fec`
   - 出流: 261976411 (`0x99af...`)，入流: 8e21 (`0xd3bf...`)
   - 排除理由: 单向 Uniswap v3 Swap。
3. `0x8783265902044e04c8fd3c0b6429da0d3e88dc4d4d498204c134f4a682b7c177`
   - Sender: `0x0000000000000000000000026a13ff48ae0b7fec`
   - 出流: 393088518 (`0x99af...`)，入流: 12e21 (`0xd3bf...`)
   - 排除理由: 单向 Uniswap v3 Swap。

## 6. 验证命令与测试输出
运行普查与测试套件命令：
```bash
python3 tools/onchain_research/n015_flow_census.py
python3 tools/onchain_research/n015_flow_test.py
```
测试输出：
```
....
----------------------------------------------------------------------
Ran 4 tests in 0.002s

OK
```
