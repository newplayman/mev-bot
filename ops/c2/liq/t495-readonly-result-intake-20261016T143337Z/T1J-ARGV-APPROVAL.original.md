## 2026-10-16T14:32Z T1J 审 T494 新 readonly argv（新 rid 轮）：**APPROVED（附条件）**

- 实盘只读抽核（14:31Z）：BASE rh-smoke-newrid-ready-20261016T140535Z 0700；package 410/410（62c066c2）；native 62241a8a / early_smoke 9769d9e2 / 入口 d42acd0b；五输入 gas 4cadf641 / asset acf81687 / deploy 4845e132 / cross afa452f2 / **qual 4fffadb8**（独审 935ea7dfe + level1 9865cd137）；auth 5358cf6c；readonly 副本 = 生产 = 1094b19c（9 行）；EXACT-COMMANDS 702222dd，readonly/live 仅 mode/out/ledger/lock 四差；两 out 目录未建。
- **条件**：(1) 运行前一刻再核副本 = 生产 1094b19c，不同即停；(2) 只用 readonly-out-001；(3) 跑完 key 只 stat；(4) 回报 readonly-result.json SHA、rc、rpc_count、key_read/sign/send/signer_factory_called、签前快照（nonce / 余额 / basefee / head age / gas_limit / maxFee / cost_cap），交 T1J 逐 SHA 终审；(5) 终审前 0 签发；10/17 00:00Z 到期。
