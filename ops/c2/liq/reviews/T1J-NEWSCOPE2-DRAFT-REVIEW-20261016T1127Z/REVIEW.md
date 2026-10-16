# T1J 审 c2 新授权段草稿 T468（2026-10-16T11:27Z）——**ACCEPT，可交用户本人在 t2-liq 贴**

草稿：ops/c2/liq/t468-smoke-finalgate-newscope-draft-20261016T112420Z/USER-AUTH-DRAFT.txt，SHA **20c59b83a4e192b7bb489921032540af322c3fb44bc5d2ec9464f597cad94ae4**（3075 B，6 行，无 [A/B] 占位）。

| 检查 | 结果 |
|---|---|
| 覆盖根因（final gate 用 3×新 basefee 对旧 cap） | 第 1 条：只按实签 gasLimit×max_fee_per_gas_wei 计成本，要求最新 baseFee ≤ 实签 maxFee，保留全部原帽 |
| 签名器后移 / key_read 真值 | 第 1 条 |
| 新 rid 最窄终态 | 第 2 条：只限 rh-smoke-26553611…（一级实盘核：seq6 reserve nonce 319 / 9454536000000 smoke，seq7 unknown SmokeBlocked terminal=false）；不通用、不清其它 UNKNOWN、不用 settle 冒充、旧终态可读 |
| 测试要求 | 第 3 条：真实 RPC 回放到合成 key 签名边界、+0.6% basefee 不误拦、超实签 maxFee 与越帽拒绝、闸失败不读 key、8 行账本副本单次终态与负例（**正是 T1J 记忆里"终审前离线模拟 final gate"的要求**） |
| 追加前同轮对账事实 | 第 4 条：nonce 319/319、余额 1798090000727195（一级 11:22Z 链上只读同）、账本 SHA a479103b（一级 11:26Z 实盘同，8 行） |
| 额度/窗口/帽 | 不新增额度、单笔 ≤3e13、窗口仍至 2026-10-21T19:38:20Z、其它沿 R2；累计 70145101650000 不重置 |
| 范围外 | native_ledger_rebuild / 合约 / 签名提交原语 / 其它资金闸不改，范围外交回 |
| 期限 | bootstrap 2026-10-17T00:00Z；旧 readonly / 旧 gate5 不复用 |

已知局限（不阻断，告知用户）：若本轮再次在签名前被其它闸拦下，会再产生一条 UNKNOWN，届时仍需新贴原文（本段刻意不做通用释放）。
