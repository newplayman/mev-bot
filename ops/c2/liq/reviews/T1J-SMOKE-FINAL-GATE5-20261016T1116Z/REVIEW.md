# T1J 冒烟逐 SHA 最终终审（gate 5）——**ACCEPT**（2026-10-16T11:16Z）

依据用户 v3 原文（190ef2ae，用户在 t2-liq 亲贴并选 A）："之后重跑实盘机同CLI readonly全路径PASS、key仅stat并经一级逐SHA最终终审ACCEPT，才准下面1次smoke，任一不过0发送"。本审只确认闸门已齐；是否执行、何时执行，由 t2-liq 按用户原文自行判断，一级不代写授权。

## 逐 SHA
| 项 | 值 | 核对 |
|---|---|---|
| 候选包（实盘） | SOURCE manifest af881af3，93/93 | 一级 11:11Z 实盘逐项 |
| native_wei / early_smoke / entry / create_entry / r2_sender | 25c5a577 / 19a1deff / 433b0f9f / ca5f26c7 / 98ab1262 | readonly frozen_binding 同 |
| 五输入 | gas 6654003f / asset acf81687 / deploy 4845e132 / cross afa452f2 / qual 40c6a609 | 实盘 sha256sum 同 |
| authorization | 5358cf6c（= 账本 seq3 envelope_sha256） | 同 |
| 资格 | smoke_qualification ACCEPT；独审 ART 1c6de080b、level1 ART b77ae6cb1 溯源 PASS | readonly 内置 |
| gas 审 | GAS-BOUND-REVIEW 2f7d5564（ART 3a34f852）溯源 PASS；gas_blocker None | readonly |
| 命令 | EXACT-COMMANDS.json 046b9b73；readonly/live 只差 mode/out/ledger/lock | 一级逐项 |
| readonly 结果 | readonly-result.json e99169d0，rc 0，READY_FOR_REVIEW，rpc 33，data_pass true，head_gate pass，stop CLEAR | 实盘只读 |
| 签前快照（11:13Z） | nonce 319/319；余额 1798090000727195；basefee 20274000；head age 0.78 s；N 90033439 | — |
| 成本 | gasLimit 156000 × maxFee 60582000 = 9450792000000 wei ≤ 3e13 单笔帽；ledger_preview：day 可用 1e15、envelope 可用 1929854898350000、pending 0 | — |
| 动作 | key_read / sign / send / signer_factory_called / production_lock_touched / ledger_written 全 false；key 仅 stat（regular、0600、65 B、1 link） | t2 REPORT-T464 |
| 账本 | 生产 = readonly 副本 = 81020cf0（6 行，seq5 not_submitted） | 运行前后一致 |
| **签名路径（本轮新增，避免重蹈 T273）** | 在实盘机同 venv（eth-account 0.13.7），用合成 key 按 early_smoke.py:607 的字典结构实签：**SIGN OK，373 B，type 2**；解码 chainId 4663 / nonce 319 / to fa63…9abe / value 0 / gas 156000 / maxFee 60582000 / prio 0；data SHA = calldata_sha256 1096e123；recover = 合成地址；nw.EOA 与 deployment_address 均为 EIP-55；from 不符被正确拒绝 | 一级实跑 |

## 预期链上行为
calldata legs=0 → 合约 BAD_LEG_COUNT 早退（readonly 模拟 status 0、gas_used 32779，estimate_expected_reason true）。这是设计中的早退冒烟：证明发送、上链、回执全路径可用，不做套利；预计实耗约 32779 × basefee ≈ 6.6e11 wei。

## 执行约束（来自用户原文 + T1J）
- 只在新唯一输出目录 `execution/live-out-001` 执行 1 次 future_live 命令（EXACT-COMMANDS 046b9b73），**不重试、不替换、不回退**；签发与回执收尾按原文。
- live 命令会在锁内重新做签前全部闸门；任一不过即 0 发送。
- 结束后回报：tx hash、回执（status / gasUsed / effectiveGasPrice / 块号）、账本新行（应为 reserve → settle）、余额变化、submit-audit；一级会做只读复核。
- bootstrap 2026-10-17T00:00Z 到期；过期须先重建 proof 并重做 readonly/终审。
