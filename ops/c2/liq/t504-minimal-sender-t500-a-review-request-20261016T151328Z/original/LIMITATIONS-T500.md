# T500 限制与未决项

- T500 所有 ledger / cross-sender 输入均为明确标记的 synthetic same-schema fixture。11 行样本表示“9 行前缀 + nonce 319 reserve/settle”，按 frozen parser 得到 next nonce 320、累计 `70810646466000 wei`；新 fee 为 `665544816000 wei`。它不是 T497 生产 ledger 的原件、SHA 或只读证明。
- 另一个 12 行 synthetic 样本把当前日 proof 固定在 nonce 319 后再结算 nonce 319；当前 ledger 到 nonce 320 时，sender 拒绝该旧覆盖。11 行缺当日 proof 样本得到 `NATIVE_LEDGER_CURRENT_DAY_PROOF_NOT_READY`。实际 T497 当日 proof 原件、逐项来源文件及 ledger SHA 尚未交付/核对，生产仍 `NOT_READY`。
- 当前日 gate 是必需条件，不构成生产授权，也不代替外部证据核验。T1J 要求的完整 A 类独审、最终实盘 read-only gate、签名机/ledger/lock 状态、完整 6h 数据、POSTHOC-lite ≥70% 及本轮新批次用户授权均未在本单做或声称通过。
- native_wei.py `62241a8a…1619f59`、early_smoke.py `9769d9e2…a18f4dd`、T449 bridge `d8566d32…cc3959b9`、R2 sender、create entrypoint、ledger rebuilder、runtime 均保持对应冻结 SHA；R2 cap、nonce/unknown 熔断、owner/value0、桥 calldata、route/UA/8s/单次提交、receipt fee 收尾未放宽。
- 原 R2/R3 历史测试 stdout/stderr/exit 从已接受 T471 原件逐字节复制并核对，未重跑会持久化合成 signer 文件的旧套件；T471 16 项 bridge 回归与 T500 32 项整合测试均留有原始 stdout/stderr/exit。无签名调用、无签名正文/key 落盘。
- 本单只在 Mac 外置盘工作区执行，nice 10；无外连/SSH/RPC/feed、真实 key、节点代码执行、生产锁/账本写入或服务修改。T497 用户给出的交易/nonce/balance事实未作链上或主机只读复核。
