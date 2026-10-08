# Feed 顺序影子中的 ArbOS typed internal transaction

## 已核对的 wire 与身份

Nitro v3.9.6 固定引用的 geth 子模块为 `a983a4af77a05584a9929ff7c68db98921c22116`。其 `core/types/transaction.go` 定义 `ArbitrumInternalTxType = 0x6a`；`arb_types.go` 的结构只有 `ChainId` 与 `Data`，编码是 EIP-2718 type byte `0x6a` 后接 RLP `[chainId, Data]`。该 wire 中没有 20-byte target。官方 signer 将 sender 与 `to()` 派生为 ArbOS 地址 `0xa4b05`。原先的 `0x6a || 20-byte target || calldata` 假设已移除，不作为诊断或实证格式。

L2 feed item subtype `0x6a` 与 EIP-2718 transaction type `0x6a` 是两个域。当前仅在 feed `kind=4` transaction wrapper 中识别内部 typed transaction；裸 L2 subtype `0x6a` 被视为 opaque 并拒绝。未知 feed item kind 也拒绝，不静默跳过。常规 kind=4 交易保留原始 signed bytes。

StartBlock selector 为 `0x6bf6a42d`。官方 ABI 声明为 `startBlock(uint256 l1BaseFee, uint64 l1BlockNumber, uint64 l2BlockNumber, uint64 timePassed)`。解码器要求 selector 与四个32-byte word，且后三个 `uint64` ABI word 的高24字节为零，并与输入 L1 context、当前 header number 和 `timestamp - parent_timestamp` 比对；缺 parent timestamp 则拒绝校验。ABI 类型来源于 Nitro v3.9.6 `ArbosActs.go` 及依赖 `nitro-precompile-interfaces` commit `f49a4889b486fd804a7901203f5f663cfd1581c8` 的 `ArbosActs.sol`。

官方源码副本、URL、commit 与 SHA256 清单位于 `artifacts/ops/t2/feed/T007-batch2-logs/arbos-code/official-source/manifest.json`。feed typed transaction 与源码核对只证明 wire 解码规则；目标节点实际 Nitro/ArbOS 版本仍未知。 本地 posthoc codec fixture `tools/feed_sequential_shadow/fixtures/arbos_typed_internal_posthoc.json` 来自 T006 `snapshot-final/blocks.jsonl` 的块 83009195（父块 83009194）：用 RPC `chainId=0x1237` 与 `input` 重建 `0x6a || RLP([chainId,Data])`，测试以 Keccak256 匹配 RPC hash `0xbeea7a37949a1a72d43b9541f67460e4798d82366198afcf83ae7042e29b7a20`，并核对 l2BlockNumber=83009195、timePassed=0 与两个 header timestamp 差。该样本是后验序列化验证，不代表feed时可用，也不执行transition或证明收益。

## 当前实现边界

默认 `arbos_system.mode=fail_closed`。显式 step 需匹配 feed 序号、父 hash、块号、chain type、RLP Data 与环境 chain ID；target 必须是由 geth 规则导出的 `0xa4b05`。header-generated step 需要绑定 header 与实现摘要，但摘要由调用方提供，当前没有实现白名单，所以 `source_verified=false`。非空 caller state patch 一律拒绝。

Canonical `startBlock` 通常由 Nitro 从 canonical header 和 L1 context 生成/前置，不能假定 feed 一定携带它。后验 debug trace 或状态 patch 不能证明该状态在 feed 时可用。完整 transition 本批仍 **BLOCKED / UNSUPPORTED**：参考 Nitro v3.9.6 的 startBlock 还可能更新 EIP-2935 history storage、记录 L1 block、两次处理 retryable（可能影响退款/余额）、更新 pricing model 并检查 ArbOS 升级。当前没有在本工具中实现或验证这些状态依赖；不得以普通EVM诊断结果作资格预测。

显式 `diagnostic_continue` 只允许继续普通 EVM 前缀诊断，输出必须保持 `qualified=false` 且标污染，overlay/pool prediction 不可作为实际状态。声明 `execution_family="arbitrum_nitro"` 但未提供系统 step 时状态为 `ARBOS_MISSING`。目标链 ID 不从默认值推断；父级报告的 feed host `feed.mainnet.chain.robinhood.com` 与五个样本 full blocks 中 `chainId=4663` 是该批来源证据，不推出其他 Arbitrum 网络配置。

## 反造假要求

> 1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
> 2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
> 3. **判据退化要自己发现并报告。** 分母接近0、某档n过小时显式标DEGENERATE并排除出总判，不得混入总裁决。
