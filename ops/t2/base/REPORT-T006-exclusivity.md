[DONE] T-006 exclusivity 字段核验：`encodedOrder` ABI 包含 `exclusivityOverrideBps=25`（0.25%），不是严格独占。
依据：官方 V3DutchOrderLib/CosignerData ABI 顺序离线解码；官方 Reactor/ExclusivityLib 在活跃独占期对非独占 filler 放大输出金额。
这解释了 `decayStartBlock` 前 2 块、filler 不等于 exclusiveFiller 的协议许可路径；还需既有 receipt/transfer 确认实际数量。
未发 RPC、API 或交易请求；净利未核。
详见 `docs/base/T006_EXCLUSIVITY_CHECK_CN.md`。
