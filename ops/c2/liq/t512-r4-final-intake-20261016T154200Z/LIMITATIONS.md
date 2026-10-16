# LIMITATIONS / 当前 NOT_READY

1. 本交付是离线候选和测试，不是生产授权。没有读取真实 key、调用 signer、签名、连接官方 RPC/feed、取得生产锁、写真实 ledger、执行发送或服务/节点操作。生产默认仍关闭。
2. 转换证明只用 T499/T459 两条历史 BOUND 记录。两条原始 calldata 分别为 maxBlock=N+8；离线证明令 N_obs=N，生成 maxBlock=N+1。deadline 原样保留。原字节与变体长度相同、hash 不同，只有原字节标为 BOUND；变体是 unsigned 记录，不是实时 sender candidate。
3. 原始 journal 只有 `calldata_sha256`，没有长度字段。不能凭空补 journal length；绑定时用 selected event `would_send.calldata_bytes` 与 bridge output `bytes` 双向交叉比较，并与 journal/event/output 的同一 hash 校验。
4. `five_samples_output_1792163373.json` 里只有两条 BOUND_AND_VERIFIED_SUCCESS，其余样本是 MISSING_STATE；2/2 可绑定测试不代表五条全覆盖。两条 legacy deadline 也不能证明当前候选仍新鲜。
5. sign-time transformed SHA 在 intent/签名输入/tx input/receipt contract 中校核；已有 gas 证据继续绑定原始 BOUND calldata SHA，并通过 decoded route/hash 与“只改 maxBlock”字段差证明联系。一级最终 A 审需审这个证据关系。
6. P1 回滚策略在代码与合成 hash-linked ledger 上覆盖：status 0 按连续次数和真实 wei fee 计；≥10 或达到已批 cap 停；status 1 净利≤0 一次停；UNKNOWN 一次停；正净利清连续数但不清日费。`usd_rollback_cap_wei` 是既有 approved wei 字段名，函数只取 min(该 wei 值, 冻结 native cap)；缺值拒绝。批量草稿规则仍待一级批准。
7. 本轮没有完整 A 类独审、6 小时观测、POSTHOC-lite ≥70%、nonce 320 当前日新 proof、生产账本/实际发送机只读验证、最终批次原文授权。旧 nonce 319 proof 不得用于 nonce 320。缺任一项都不能把候选标成可发送。
8. 完整 A 审留给最终整包一次进行；本报告不自签 ACCEPT。
