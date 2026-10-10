# N015-FLOW 交付文档 (v2 Flash-High 严谨修复版)

## 1. 任务概述与修复背景
本任务执行 Flow 链只读普查（Flash-High 修复档），针对前序失败证据（`failure_evidence`）中的核心缺陷进行离线修复与 Cadence 深度验证：
- **缺陷 1 修复**：原严格判据忽略 `status_code`、`actual swaps >= 2` 与中间资产库存流失，旧 AST 误判失败与亏损合成用例。本轮重构严格套利判据引擎（`evaluate_strict_arbitrage`），显式增加执行状态成功校验、至少 2 个实际 DEX swap 检验、同资产 A gross 出入及净正检验、全中间资产 dust 容差检验（`abs(net_B) <= dust_threshold`），坚决排除用户合成负例（`synthetic_original_AST`：status=0, actualDEX=0, B_out=2000000 坚决返回 False）、失败状态负例、单 DEX 负例、中间库存流失负例与赠款 mint 负例。
- **缺陷 2 & 3 修复**：Cadence 域补充采集真实 execution results（`/v1/transaction_results/{id}`），捕获 Sealed 状态、`computation_used` 以及 `FlowToken.TokensWithdrawn/Deposited`、`FlowFees.FeesDeducted` 与 `EVM.TransactionExecuted` 事件；同时完成交易 script 字段的 Base64 解码，明确声明 Base64 解码仅为入口说明，不能作为执行证据，必须以 execution results 为准。
- **缺陷 4 修复**：明确全网日志/receipts 与原生 FLOW 手续费/内联调用/提成洞的局限性；空检测集触发 `DEGENERATE` 退化，坚决不把空检测集等同于总体 0 或上界，总体结论保持 `strict_overall: "UNKNOWN; old0 rejected"`，各项会计缺项均标 `UNKNOWN`。

- **工作区路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-flow`
- **独立分支**: `nevm/n015-flow`
- **Commit SHA**: `063a8a1456c3fd1d96ea9647a101a345fe514afb`
- **数据新缓存目录**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/FLOW/20261010T214602Z-high` (实际占用约 1.2 MB，远低于 2GB 上限；原缓存目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/FLOW/20261010T214602Z` 严格保持只读)

## 2. 冻结窗口与免鉴权公共端点
- **冻结时间窗口**: UTC 2026-10-10T20:45:00Z 至 2026-10-10T21:45:01Z (3601s)
- **Flow EVM 范围**: 区块 81346465 至 81350965 (4501 个区块，平均出块时间 0.80s)
- **Flow Cadence 范围**: 高度 167351627 至 167356126 (4500 个高度，平均出块时间 0.80s)
- **免鉴权端点**:
  - Flow EVM JSON-RPC: `https://mainnet.evm.nodes.onflow.org` (HTTP 200)
  - Flow Cadence Access REST API: `https://rest-mainnet.onflow.org/v1` (HTTP 200)

## 3. 数据覆盖与普查审计
- **Flow EVM 兼容层**:
  - 全量普查 4501 个区块内全部 810 条 ERC20 Transfer 日志（涉及 777 笔独立交易）。
  - 筛选包含 >=2 条 Transfer 日志的多重转账候选 21 笔，100% 逐笔解析 receipt 与代币出入流水。
  - 严格循环套利证明数量：0 笔（经检查均为单向 DEX Swap、流动性变动或单向转账，且 DEX swaps 计数为 0 < 2）。
- **Flow Cadence 原生层**:
  - 均匀抽样 20 个高度（seed=42，分母 4499，覆盖率 0.44%），交易包含系统/EVM 批次调用与原生 NFT/FT mint/transfer。
  - 针对 EVM batch、FungibleToken、TopShot 等 7 笔典型交易，补充调用并落盘 Sealed 状态 execution results，证实 status_code=0、包含 `FlowToken.TokensWithdrawn/Deposited` 与 `EVM.TransactionExecuted`，未见原生 DEX swap 调用。

## 4. 判据退化说明与裁决建议
- 严格循环套利证明集为空（0 笔），触发 `DEGENERATE` 退化判定。
- 遵循硬线要求：不把空检测集当作总体为 0 或上限，总体结论标 `strict_overall: "UNKNOWN; old0 rejected"`，相关会计净额与缺项保持 `UNKNOWN`。
- 建议：`待一级裁决`。

## 5. 真实候选样本与独立断言 (>=3 笔真实交易)
1. `0x3f3e90ad85dc416875e288efe51b43e98968f3fe1a4faed3b6139fda88cc0c04`
   - Sender: `0x0000000000000000000000026a13ff48ae0b7fec`
   - Status: success (status_code: 1, gas_used: 129966)
   - Outflow: 163701714 (代币 `0x99af3eea856556646c98c8b9b2548fe815240750`)
   - Inflow: 5000000000000000000000 (代币 `0xd3bf53dac106a0290b0483ecbc89d40fcc961f3e`)
   - Actual DEX Swaps: 0 (< 2)
   - 排除理由: `INSUFFICIENT_ACTUAL_DEX_SWAPS(count=0,required>=2); UNIDIRECTIONAL_SWAP_DIFFERENT_ASSETS`
   - 原始文件: `evm_rcpt_00.json` (SHA256: `d69d7ed4...`), `evm_tx_00.json` (SHA256: `3d581000...`)
   - 浏览器: [Flowscan EVM](https://evm.flowscan.io/tx/0x3f3e90ad85dc416875e288efe51b43e98968f3fe1a4faed3b6139fda88cc0c04)
2. `0xbe4e7681c2d1a4bc5a60e4e6d001669c3d8cbe2c7a99ed5a9d68f3af601cdf0e`
   - Sender: `0x0000000000000000000000026a13ff48ae0b7fec`
   - Status: success (status_code: 1, gas_used: 124074)
   - Outflow: 261976411 (代币 `0x99af...`)
   - Inflow: 8000000000000000000000 (代币 `0xd3bf...`)
   - Actual DEX Swaps: 0 (< 2)
   - 排除理由: `INSUFFICIENT_ACTUAL_DEX_SWAPS(count=0,required>=2); UNIDIRECTIONAL_SWAP_DIFFERENT_ASSETS`
   - 原始文件: `evm_rcpt_01.json` (SHA256: `fce49a6b...`), `evm_tx_01.json` (SHA256: `77211035...`)
   - 浏览器: [Flowscan EVM](https://evm.flowscan.io/tx/0xbe4e7681c2d1a4bc5a60e4e6d001669c3d8cbe2c7a99ed5a9d68f3af601cdf0e)
3. `0x8783265902044e04c8fd3c0b6429da0d3e88dc4d4d498204c134f4a682b7c177`
   - Sender: `0x0000000000000000000000026a13ff48ae0b7fec`
   - Status: success (status_code: 1, gas_used: 124090)
   - Outflow: 393088518 (代币 `0x99af...`)
   - Inflow: 12000000000000000000000 (代币 `0xd3bf...`)
   - Actual DEX Swaps: 0 (< 2)
   - 排除理由: `INSUFFICIENT_ACTUAL_DEX_SWAPS(count=0,required>=2); UNIDIRECTIONAL_SWAP_DIFFERENT_ASSETS`
   - 原始文件: `evm_rcpt_02.json` (SHA256: `4ea583a4...`), `evm_tx_02.json` (SHA256: `da6286fa...`)
   - 浏览器: [Flowscan EVM](https://evm.flowscan.io/tx/0x8783265902044e04c8fd3c0b6429da0d3e88dc4d4d498204c134f4a682b7c177)

## 6. 验证命令与测试输出
运行普查与单元测试套件：
```bash
python3 tools/onchain_research/n015_flow_census.py
python3 tools/onchain_research/n015_flow_test.py
```
测试实际输出：
```
...........
----------------------------------------------------------------------
Ran 11 tests in 0.003s

OK
```
包含合成套利正例测试、用户 AST 失败证据测试、状态失败测试、单 DEX 测试、中间库存流失测试、赠款 mint 测试、Cadence execution results 审计、Base64 脚本解码、以及三笔候选 SHA256 独立性与排除理由断言。
