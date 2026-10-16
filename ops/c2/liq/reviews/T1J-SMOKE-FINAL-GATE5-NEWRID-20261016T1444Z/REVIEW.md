# T1J 冒烟逐 SHA 最终终审（新 rid 轮，gate 5）——**ACCEPT**（2026-10-16T14:44Z）

依据：用户在 t2-liq 亲贴的 T468 原文（20c59b83 / strip 765ec6af）第 4–5 条。本审只确认闸门齐；是否执行由 t2-liq 按原文自核，一级不代写授权。

| 项 | 值 | 核对 |
|---|---|---|
| 候选包（实盘） | BASE rh-smoke-newrid-ready-20261016T140535Z；package 62c066c2 410/410 | 一级 14:31Z 实盘逐项 |
| 冻结码 | native 62241a8a / early_smoke 9769d9e2 / r2_sender 98ab1262 / create_entry ca5f26c7 / 入口 d42acd0b | readonly frozen_binding 同 |
| 五输入 + 来源 | gas 4cadf641 / asset acf81687 / deploy 4845e132 / cross afa452f2 / qual 4fffadb8；cross 来源 create-closeout-archive bc60e8e4（readonly#1 漏布，已原样补） | 实盘 sha256 同 |
| 资格 | smoke_qualification ACCEPT：独审 ART 935ea7dfe + level1 ART 9865cd137 | readonly 内置 provenance |
| 命令 | EXACT-COMMANDS 702222dd；readonly 用 out-002（001 失败原样保留）；live 只差 mode/out/ledger/lock | 一级逐项 |
| readonly 结果 | readonly-out-002/readonly-result.json **3f77f5df**；READY_FOR_REVIEW、rc 0、rpc 33、data_checks 全 True、head_gate pass、stop CLEAR、gas/ledger_blocker None | 实盘只读 |
| 动作 | key_read / sign / send / signer_factory_called / production_lock_touched / ledger_written 全 false；key 仅 stat | t2 REPORT-T496 |
| 签前快照 | nonce 319/319；余额 1798090000727195；basefee 20440000；head age 0.31 s | — |
| 成本 | gas 156000 × maxFee 60954000 = 9508824000000 = cost_cap ≤ 3e13；ledger_preview：9 事件、pending 0、day 可用 1e15、envelope 可用 1929854898350000 | — |
| 账本 | 生产 = 副本 = 1094b19c（9 行，seq8 not_submitted） | — |
| **合成 key 实签（本轮）** | 实盘同 venv：SIGN OK 373 B，type 2；解码 chainId 4663 / nonce 319 / to fa63…9abe / value 0 / gas 156000 / maxFee 60954000；data SHA = calldata_sha256 b6b7108a | 一级实跑 |
| **最终闸模拟（本轮）** | 按新规则（实签 maxFee × gas ≤ reserve/帽，且最新 basefee ≤ 实签 maxFee）：basefee +0% / +0.6% / +1% / +5% / +50% / +198% 均放行，+200% 拒（交易本身失效）；另一级离线重跑 t472 17/17 + T464 真实 42 帧回放 6/6 | 一级实跑 |

## 预期链上行为
legs=0 早退：合约 BAD_LEG_COUNT 回滚，实耗约 32779 × basefee ≈ 6.7e11 wei；证明发送、上链、回执全路径可用，不做套利。

## 执行约束（原文 + T1J）
- 只执行一次 EXACT-COMMANDS 702222dd 的 live 命令，新唯一 out = execution/live-out-001，**不重试、不替换、不回退**。
- live 会在锁内重做全部签前闸门；任一不过即 0 发送（再出 UNKNOWN 须报 T1J，不自行处理）。
- 结束回报：tx hash、回执（status / gasUsed / effectiveGasPrice / 块号 / canonical ≥15）、账本新行（reserve → settle）、nonce 320、余额差 = 实费、资产不变。
- bootstrap 2026-10-17T00:00Z 到期。
