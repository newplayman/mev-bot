[DONE] T637 bootstrap目标与动态cursor设计纠正已落；仅方案

`ops/c2/liq/t637-native-readonly-extension-genesis-cursor-policy-design-20261016T223407Z`。已核实际verify_native_ledger→冻结NativeWeiLedger._load→verify_attempt_history、持WalletLock→ArbExtensionLedger.initialize(O_EXCL)→后续extension.load调用链；禁Native initialize/BootstrapProof/daily_proof。锁内链nonce/11行b1a/完整历史等wrapper检查仍需最窄已审入口，现CLI无bootstrap模式，命令候选明确NOT_RUNNABLE，不冒已实现。

cursor冻结生成器/策略，运行时同FD有界完整前缀SHA/计数/boot/mono，前缀只未尝试/排除，不settled、不预塞未来offset。原300ms含准备锁等待，不改clock。旧方案/候选源不改，0RPC/SSH/生产写。
