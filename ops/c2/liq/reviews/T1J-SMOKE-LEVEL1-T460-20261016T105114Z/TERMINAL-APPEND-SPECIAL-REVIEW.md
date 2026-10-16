# T1J 终态追加专项审 + 18 键 level1（2026-10-16T10:52Z）——**ACCEPT（附条件）**

依据用户 v3 原文（190ef2ae，用户已在 t2-liq 亲贴并选 A）："非作者独审ACCEPT、18键双角色资格及一级'终态追加专项审'ACCEPT后，才准t2在生产钱包锁持有下复核同轮对账并仅追加该终态一次"。

## 证据
| 项 | 结果 | 证据 |
|---|---|---|
| 候选身份 | PASS | manifest af881af3（93 项，一级临时副本逐项 93/93）、closure f76be5df、入口 aee69098、native_wei 25c5a577 |
| 离线测试一级复跑 | PASS | 临时副本：入口 4/4、全量 122/122（另 T436 首版 6/6、118/118） |
| 非作者独审 | PASS | 同一非作者 UUID 01a14428…（luna xhigh），终稿 ACCEPT（raw d724580f / 包装 review 072c6de9），ART 提交 1c6de080b；冻结 verify_review_provenance 实跑 PASS |
| 18 键 level1 | PASS | `t1_level1_smoke_verify.py` 58/58 all_ok、exit 0、0 网络 0 key（本目录 level1-verify.*）；请求副本只补了 independent_review_sha256=072c6de9（取自已提交 INDEPENDENT-COMMITTED.json，已核与 review_path 字节一致），原请求未改 |
| 材料 | PASS | gas-plan 6654003f / asset-plan acf81687 / cross-sender afa452f2 与 T420 同；deployment-evidence 仅按 A 改为 4845e132 |
| 旧 finding 归因 | 已裁 | settle(0)/held=True 为旧基线既有、默认加载仍拒、入口不走 generic append → 不阻断（INBOX 10:2xZ 裁定，已知限制） |
| 实盘机只读现状（10:51Z）| PASS | 生产账本 SHA caece7c1（5 行原样）；证据目录 `/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence` 尚不存在；T273 live-out-001 无 submit-audit.jsonl；入口内 RPC 172.31.20.134:8547 可达，chainId 0x1237 |
| no-trace 依据 | 接受 | 不是靠脚本常量：(1) nonce 319 若曾上链或进 mempool，latest/pending 必为 320，同轮对账要求 319/319；(2) 余额逐 wei 不变；(3) eth-account 在字段校验阶段即抛 TypeError（T1I 合成 key 复现），签名字节从未产生；(4) submit-audit 缺席、submit 未调用 |

## 附带条件（t2 执行时必须满足，任一不满足即停、保全现场、报 T1J）
1. 只运行冻结入口 aee69098，运行前在实盘机暂存副本上逐项核 af881 manifest 93/93；不调用 generic append/settle/任何 helper。
2. 运行日志记录取锁 UTC；对账 captured_utc 必须晚于取锁；只用同轮新对账，不用 09:09Z 夹具。
3. 入口一旦在建好证据目录后 STOP：**不删、不重跑、不手改**，原样保全并报 T1J（该目录由入口独占创建，残留会挡住重跑，需另裁）。
4. 追加成功后回报：账本新 SHA 与行数（应 6 行、seq5 not_submitted）、event_sha256、证据目录清单与权限（文件 0400 / 目录 0500）、_load 后 next_nonce=319 / envelope=70145101650000 / unknown=false。
5. 之后以同一 af881 候选 + 本 18 键在实盘机同 CLI 跑 readonly 全路径（须证明永久 artifact 可重载）+ key 仅 stat → 交 T1J 逐 SHA 最终终审；终审 ACCEPT 前 0 签发。
6. bootstrap 2026-10-17T00:00Z 到期；过期须先重建当日 proof 再重做 readonly/终审。

本审只放行"持锁追加终态一次"，不放行签名或发送。
