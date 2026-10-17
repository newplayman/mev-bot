# T1K 原始拒绝反例（按本轮输入保留）

T665 `r7_batch.py` 中 `main()` 先 `ReadonlyObservation.start()`，随后读取 cursor policy、evidence bundle 与 inputs，直到 `prepare()` 才首次 stat signer path 并填入 `(dev, inode)`。在此窗口 `_c4_audit()` 只能拦精确原路径；alias 检查因 `key_identity is None` 跳过。

合成反例 inode 为 `(dev=7, inode=42)`：`prepare()` 前通过 hardlink alias open 可成功；采样后同 alias 被阻断。原反例合计 `key_read=0`（alias open 未计入），但这是检查窗口缺失，不代表生产 key 被读取。本轮未接触或 stat 任何真实 key。

本轮新负例将 synthetic hardlink 放在真实 `main()` 顺序中的首个 `load_evidence_bundle` 读取尝试：只允许 config 最小读取和完整 config loader / cursor loader先行；alias open 立即 `C4_KEY_CONTENT_OPEN_FORBIDDEN`，输出 `key_read=true`，测试文件内容未返回。
