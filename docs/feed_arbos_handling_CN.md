# Feed 顺序影子中的 ArbOS typed internal transaction

## 已核对的 wire 与身份

目标构建的只读身份记录为 `nitro/v3.12.1+70fa99a-20260929T140226Z/linux-amd64/go1.25.12`，chain ID `0x1237` (4663)。父级提供的 ArbSys `arbOSVersion()` 锚定调用原件 `artifacts/ops/t2/feed/T007-live-capture/20261008T0812-readonly-arbos-version.json` SHA256 `d44cfe894032ae418f6fb24ac135aae5b05d9da7e8ec47b95f2ff7d6ec23784e` 返回 raw uint 116；源码 `precompiles/ArbSys.go` 将其解释为 `55 + ArbOSVersion`，即 ArbOS 61。运行时证据仍是父级采集，不由本机请求产生。目标 Nitro commit 为 `70fa99a6e711f09eedd96a907290c3df0f3bcf7d`，geth 子模块 `5eee8f546e7602b7deeef7909f291bbebc77e233`。归档及文件摘要在 `artifacts/ops/t2/feed/T007-live-logs/arbos-source/manifest-v3.12.1.json`。

该目标 geth 的 `core/types/transaction.go` 定义 `ArbitrumInternalTxType = 0x6a`；`arb_types.go` 的结构只有 `ChainId` 与 `Data`，编码是 EIP-2718 type byte `0x6a` 后接 RLP `[chainId, Data]`。wire 中没有 20-byte target。官方 signer 将 sender 与 `to()` 派生为 ArbOS 地址 `0xa4b05`。解码器按此格式处理；早期 `0x6a || 20-byte target || calldata` 假设不再使用。

L2 feed item subtype `0x6a` 与 EIP-2718 transaction type `0x6a` 是两个域。当前仅在 feed `kind=4` transaction wrapper 中识别内部 typed transaction；裸 L2 subtype `0x6a` 被视为 opaque 并拒绝。未知 feed item kind 也拒绝，不静默跳过。常规 kind=4 交易保留原始 signed bytes。

StartBlock selector 为 `0x6bf6a42d`。官方 ABI 声明为 `startBlock(uint256 l1BaseFee, uint64 l1BlockNumber, uint64 l2BlockNumber, uint64 timePassed)`。解码器要求 selector 与四个32-byte word，且后三个 `uint64` ABI word 的高24字节为零，并与输入 L1 context、当前 header number 和 `timestamp - parent_timestamp` 比对；缺 parent timestamp 则拒绝校验。当前 ABI 声明来自归档的目标 Nitro v3.12.1 `precompiles/ArbosActs.go`。

来源路径为 `artifacts/ops/t2/feed/T007-live-logs/arbos-source/`，Nitro/geth commit 与 SHA256 在 manifest。feed typed transaction 与源码核对证明 wire 解码规则；posthoc codec fixture `tools/feed_sequential_shadow/fixtures/arbos_typed_internal_posthoc.json` 另以 T006 块 83009195（父块83009194）重建 typed bytes，并匹配 RPC hash `0xbeea7a37949a1a72d43b9541f67460e4798d82366198afcf83ae7042e29b7a20`。它只是后验序列化验证，不代表 feed 时可用，也不执行 transition 或证明收益。

## 当前实现边界

默认 `arbos_system.mode=fail_closed`。显式 step 需匹配 feed 序号、父 hash、块号、chain type、RLP Data 与环境 chain ID；target 必须是由 geth 规则导出的 `0xa4b05`。header-generated step 需要绑定 header 与实现摘要，但摘要由调用方提供，当前没有实现白名单，所以 `source_verified=false`。非空 caller state patch 一律拒绝。

### Partial transition plan 接口

`arbos_system.transition_binding` 当前仅接收 `{nitro_version:"v3.12.1", internal_tx_source_sha256:"0xc48800495c1d4fa564c10948ea753b66be9ef47baf2c592064eb2ae01b96110a", arbos_version:<u64|null>, old_l1_block_number:<u64|null>}`。这是审阅版本的 source allowlist；调用方填写值本身不绑定运行时节点版本或锚定父态，输出仍为 `node_version_bound=false`。其它 Nitro 版本拒绝该物理 read-set 计划，避免拿目标版本槽位公式推定别的版本。

当 binding 存在时，逐步输出 `transition_plan`，包括分支值、调用次序、潜在写入、阻塞原因及 `required_reads`。已知的 storage request 输出 `physical_owner`、`physical_slot`、源文件摘要引用与“必须按 parent anchor 取值”标记。按 Nitro 3.12.1 `arbosstate.go`，ArbOS version 是 ArbOS state 根空间 offset 0；`blockhashesSubspace=0x06` 的 L1 counter 是该子空间 offset 0；`l2PricingSubspace=0x01` 的 `baseFeeWeiOffset=2`。physical slot 按 `storage.go` 的 `mapAddress` 计算。另列 L2 pricing 固定字段 offsets 0、3、4、5。动态 pricing constraints、retryable queues/tickets/refund accounts、升级配置仍是有逻辑名称但没有完整 physical read-set 的 UNKNOWN blocker。

ArbOS 61 满足 `>=40`，故 `startBlock` 包含 geth `ProcessParentBlockHash`。目标 geth `params/protocol_params.go` 的 `HistoryStorageCodeArbitrum` 对父高度使用模 `0x5ffd0` 的 ring slot；计划将该 parent-derived slot 与 `HistoryStorageAddress=0x0000F90827F1C53a10cb7A02335B175320002935` 列为明确定位的意图。目标 `internal_tx.go` 还调用 `RecordNewL1Block`（条件成立时）、两次 `TryToReapOneRetryable`、`UpdatePricingModel` 和 `UpgradeArbosVersionIfNecessary`。`required_reads` 的已知槽不是完整依赖闭包：上面列出的动态队列/多维 pricing/升级依赖没有完成解析，不能执行或 qualify。

`arbos::apply_history_only_diagnostic` 提供受限组件操作：仅在调用方给出匹配目标版本/源码摘要、ArbOS 61、锚定到当前父块的 parent-state slot value、history 合约 owner 与目标 bytecode hash 后，才将父 hash 写入**复制出的诊断 overlay**。它拒绝 `posthoc_trace_fixture` 来源、锚点不符、owner/codehash/slot/read value 不符或缺失；返回结果明确标记 `history_component_applied=true`、`full_arbos_transition_applied=false`、`canonical_state_committed=false`、`qualified=false`。调用方的证据字段仍是输入事实，函数不自行取得或证明 RPC/MPT 状态。该 API 不接入普通模拟器的 canonical commit 路径；当前已运行包 `ad53e54c` 未动态加载或调用此本地 helper，现场没有执行该组件处理。

父级离线归档的 `probe-attempt2-complete.jsonl` 含 3 个连续 `posthoc_trace_only` prestateTracer diff。三笔的 EIP-2935 写分别命中 `parentNumber mod 0x5ffd0` 槽 `0x32b2c/0x32b2d/0x32b2e`；ArbOS account 均观察到 `e54d…8202` 改变，该槽按上述源码映射为 L2 `baseFeeWeiOffset=2`。这仅说明在这三次后验 trace 中观察到的字段可由已知 layout 解释。trace 覆盖范围未经证明，观察到两个改动不能被解释为完整写集，也不能将 trace patch 用作 feed 时前向状态。

transition plan 本身不应用任何 storage 写。固定 L2 pricing 字段已有源码定位，动态 constraint/vector、retryable queue/ticket/refund、升级 schedule 仍标 `locator_known=false`；不会猜槽位。仅独立 history helper 可改写临时 overlay。无论该部分是否执行，完整 `startBlock` 资格仍 `false`，且 `node_version_bound=false`。ArbOS<40也不代表安全：retryable、pricing、升级逻辑同样未完整实现。只有将来对目标节点版本与全部父态依赖进行锚定并完成实现/差分后，才可另行评估资格闸门。

`system_noop_gates::retryable_head_read_plan` 现提供非空 timeout queue 的分阶段读集：先取 `retryablesSubspace(2)/timeoutQueueKey(0)` 的 `nextPutOffset`/`nextGetOffset`，再按 `get` 取 queue head ticket ID，最后按该 ticket 的 timeout offset 5 与 timeoutWindowsLeft offset 6 读取两项。各阶段必须同一 parent hash；Rust API 会核对输入 word 的 owner、物理 slot、锚点和 uint64 高位。父级实际只读 proof `artifacts/ops/t2/feed/T007-live-logs/system-noop-sources/actual-system-parent-proof.json` 在块 `0x4f5a0c8`（hash `0x596d72fb…7578a298`）得到 version 61、put `0x66b1`、get `0x64f9`；差值 `0x1b8`（440）说明该锚点队列非空。此 proof 标记 `mpt_verified=false`、`qualified=false`。头 ticket、timeout 与窗口数尚未取得，故当前不能判定 reaper no-op。新增门只在精确绑定的非空队列头满足 `timeout >= executing L2 header timestamp` 且读取了 windowsLeft 后，报告“条件满足、RPC值未做MPT验证”；timeout 为 0、已过期或任一字段未知都阻断。它不应用状态，也不提升完整 ArbOS 资格。

`start_block_overlay` 当前组合入口只接受 `FeedInternal0x6a` 且需要真实 feed ordinal/raw bytes。虽然底层 `validate_step` 有 `CanonicalHeaderGenerated` 的诊断校验分支，组合器不会把 header 生成的系统 tx0 冒充 feed item；该来源现在明确返回 `BLOCKED_CANONICAL_HEADER_ORIGIN_UNSUPPORTED`，完整组合只覆盖带 feed typed item 的输入形式。


Canonical `startBlock` 通常由 Nitro 从 canonical header 和 L1 context 生成/前置，不能假定 feed 一定携带它。后验 debug trace 或状态 patch 不能证明该状态在 feed 时可用。完整 transition 本批仍 **BLOCKED / UNSUPPORTED**：history helper 只覆盖其中一个已定位写，目标 Nitro v3.12.1 还会条件性记录 L1 block、两次 retryable reap（可能影响退款/余额）、更新 pricing model 并检查 ArbOS 升级。当前未实现完整状态依赖；不得以普通EVM诊断结果作资格预测。

显式 `diagnostic_continue` 只允许继续普通 EVM 前缀诊断，输出必须保持 `qualified=false` 且标污染，overlay/pool prediction 不可作为实际状态。声明 `execution_family="arbitrum_nitro"` 但未提供系统 step 时状态为 `ARBOS_MISSING`。目标链 ID 不从默认值推断；父级报告的 feed host `feed.mainnet.chain.robinhood.com` 与五个样本 full blocks 中 `chainId=4663` 是该批来源证据，不推出其他 Arbitrum 网络配置。

## 反造假要求

> 1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
> 2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
> 3. **判据退化要自己发现并报告。** 分母接近0、某档n过小时显式标DEGENERATE并排除出总判，不得混入总裁决。
