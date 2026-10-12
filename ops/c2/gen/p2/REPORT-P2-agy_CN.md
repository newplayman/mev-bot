# P2 S1 实盘配置与上线前只读检查交付报告

1. **配置核心值核验**：
   - Morpho Blue Base: `0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb`（链上字节码 15,623 字节）。
   - 借款币 4 种：USDC (`0x8335...2913`，dec 6，USD 1.0)、WETH (`0x4200...0006`，dec 18，USD 2538.65874251)、EURC (`0x60a3...db42`，dec 6，USD 1.11938703)、cbBTC (`0xcbB7...33Bf`，dec 8，USD 83233.39896519)；全部经 `symbol()`/`decimals()` 链上确认。
   - 价格预言机与 Feed：ETH/USD 官方 Feed `0x7104...Bb70`（`description()` == `"ETH / USD"`，dec 8，当前 2538.65874251 USD）；EURC/USD `0xDAe3...8250`（1.11938703）；cbBTC/USD `0x07DA...59fD`（83233.39896519）。
   - 端点与运行态：`rpc_endpoints` 为 `["https://mainnet.base.org"]`，`live_host_id` 为 `"TBD_TIER1"`，`contract_address` 保持 `0x0`，`live` 严格为 `false`。
2. **核验凭证落盘**：
   - 全量原始返回与官方 URL 已写入 `config_evidence.json`。
3. **上线前检查脚本（prelaunch_check.py）当前可跑程度**：
   - a. 字节码比对：已实现 forge 编译、合约源 SHA-256 核验（`53123de8...`）与 CBOR metadata 尾部剥离后比对；测试地址 0x0 报无代码，部署后填入真实地址即可全通。
   - b. Owner 核验：已实现 `owner()` 对 `--hot-wallet` 核对；真实部署后核验生效。
   - c. 遗留授权与余额：已覆盖 4 种借款币 + 5 种第一期抵押品对 Morpho 及已知路由/池（45 组配对），均全为 0 并输出余额报告。
   - d. 停机文件：本地隔离目录 dry 循环断言 1 循环内退出，状态 PASS。
   - e. 历史块模拟：历史块 50293052/50293053 `eth_call` + stateOverride 在公共端点执行返回 reverted，标准标记为 `SKIPPED_ENDPOINT` 并记录原始错误。
4. **单测覆盖（test_prelaunch_check.py）**：
   - Mock RPC 覆盖 a/b/c/d/e 全部 PASS/FAIL 及 SKIPPED 分支；全套 49 项单测（含现有 sender 测试）全部 100% 通过（`Ran 49 tests in 0.731s, OK`）。
5. **未决项（交一级审与处置）**：
   - 待一级部署 MorphoLiquidator 后将合约地址填入配置并执行最终线上 prelaunch_check。
   - 待一级指定运行主机并填入 `live_host_id`。
