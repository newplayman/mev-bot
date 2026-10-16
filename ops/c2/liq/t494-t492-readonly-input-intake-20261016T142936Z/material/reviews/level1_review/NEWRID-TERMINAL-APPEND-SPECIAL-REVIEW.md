# T1J 新 rid 终态追加专项审 + 18 键 level1（2026-10-16T14:03Z）——**ACCEPT（附条件）**

依据：用户在 t2-liq 亲贴的 T468 原文（文件 SHA 20c59b83 / strip 765ec6af，会话日志 11:29:12Z 逐字相等）第 3–4 条。

| 项 | 结果 | 证据 |
|---|---|---|
| 候选身份 | PASS | manifest 62c066c2（410 项，一级临时副本逐项 410/410）；入口 d42acd0b；native 6e4917ac→终版见 manifest；early_smoke 9769d9e2 |
| 非作者独审 | PASS | 同一非作者 01a14428（luna xhigh，PID 56327）ACCEPT，raw 665bb40c / 包装 13d810e4，ART 935ea7dfe；冻结 verify_review_provenance PASS |
| 18 键 level1 | PASS | t1_level1_smoke_verify 58/58、exit 0、0 网络 0 key（本目录 level1-verify.*）；level1 review.json + dispatch 本目录 |
| gas | PASS | gas-plan 4cadf641 与旧 6654003f 只差审查溯源与 early_smoke pin，数值与规则 45e5024d 不变；gas 审 87c9624a（ART 4711117525） |
| 最终闸修复（离线模拟） | PASS | 一级重跑 t472 17/17（含 +0.6%/+1% basefee 不误拦、超实签 maxFee 拒、越帽拒、闸失败不读 key）；T464 真实 42 帧回放到合成签名器 6/6 次 OK（basefee 20150000 时 final cost = reserve 9374976000000）；早先 1 次偶发 error 未复现，记需关注 |
| 签名器后移 / key_read | PASS | early_smoke：final gate → final-sign-gate.json → key_read=UNKNOWN → signer_factory → key_read=True → sign |
| 新 rid 终态证据 | PASS | 如实：signer_constructed=True、key_read_state=True、signing_invoked=False、signed_transaction_returned=False；"未签"依据 = final-sign-gate.json 缺席 |
| 追加入口顺序 | PASS | 取锁 → 生产路径 / _rpc 身份 / STOP 身份 → STOP CLEAR → 账本 a479103b → 两文件缺席 → 8 行状态 → 失败原件 89c1e146，全过才 mkdir + 锁内 4 次 RPC（captured 晚于取锁）→ 追加一次 |
| 实盘机只读现状（14:01Z） | PASS | 账本 8 行 a479103b；live-out-001 无 final-sign-gate.json / submit-audit.jsonl；新证据目录不存在；3 个 STOP 不存在；nonce 319/319；余额 1798090000727195 |
| 历史测试夹具 | 需关注 | 全量 144 项中 4 项（T178 create 回放 ×2、旧账本撕裂、network-guard socket）因本候选目录缺历史夹具失败；不在 410 清单、不涉及本次改动 |

## 附带条件（t2 执行时）
1. 只通过冻结 main()（入口 d42acd0b，带 --i-have-current-t472-terminal-append-approval）运行一次；运行前实盘逐项核 62c066c2 / 410。
2. 任一 STOP：不删、不重跑、不手改，保全并报 T1J。
3. 成功后回报：账本 9 行新 SHA、seq8 not_submitted event SHA、证据目录清单与权限、_load 后 next_nonce 319 / envelope 70145101650000 / unknown false。
4. 之后组完整新双角色 qualification（独审 ART 935ea7dfe + level1 本目录 review.json）+ gas 4cadf641 + 当日 proof，跑同 CLI readonly 全路径 + key 仅 stat，交 T1J 逐 SHA 终审；终审前 0 签发。
5. bootstrap 2026-10-17T00:00Z 到期。

本审只放行"持锁追加新 rid 终态一次"，不放行签名或发送。
