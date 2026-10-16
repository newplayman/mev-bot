# 一级（T1I）RH SMOKE 自闸(5)逐 SHA 终审 = **ACCEPT**（2026-10-16T09:01Z）

依据用户 T273 原文（USER-PASTE.txt SHA c6592abefecb60502fe30c83ce5f8e29409359d3439af6cf07149385bb51362c）二节五项自闸。本审只确认五项齐全且绑定同一最终版本；**不是**新的用户授权，live 命令只由 t2-liq 按用户原文自核后执行。

| 自闸 | 结论 | 原件 / 一级核法 |
|---|---|---|
| (1) 非作者 high 独审 gas | ACCEPT | T393 `wt-liq-t393-smoke-independent-r2-20261016T071147Z/.../GAS-BOUND-REVIEW.json`：verdict ACCEPT，绑定 early_smoke 19a1deff，审者 01a1438d ≠ 作者 01a13b70，6/6 项，112/7/11 rc0 |
| (2) 两角色 18 键资格 | ACCEPT | independent eb31cef8（ART 40598fa46）；level1 a8fb8083（ART 685dfe777，一级 58/58，冻结 provenance 自检 OK）；qualification-manifest 63f90a7e，实盘机冻结检查 state=ACCEPT |
| (3) 实盘机同 CLI readonly 全路径 | PASS | T420 `t420-smoke-qualified-readonly-20261016T085140Z`：rc0、READY_FOR_REVIEW、data_pass、stage_qualification_pass；34 RPC 全走 172.31.20.134:8547；signer_factory_called/sign/send/key_read 全 false；nonce latest=pending=319；余额 1798090000727195 wei；ledger_blocker null |
| (4) key 仅 stat | PASS | key-stat-only.json：regular、非链接、0600、ubuntu、65 B、contents_read=false；strace key_open 0 |
| (5) 一级逐 SHA | ACCEPT | 见下 |

一级本人核：
- **命令**：从用户原文机械抽取 readonly/live 两条命令，与 EXACT-COMMANDS.json 的 cwd 与 argv 逐 token 相等（25/25），仅 --mode/--out/--ledger/--lock 四值不同；五输入 SHA 相同。
- **实盘机只读直核（09:00:48Z）**：package early_smoke 19a1deff / entry 433b0f9f / native_wei ec0864d7（未改）/ create_entrypoint ca5f26c7 / r2_sender 98ab1262 / 授权 R2 5358cf6c（=原文指定）；inputs qualification 63f90a7e / gas 6654003f / asset acf81687 / deployment 6390cbb8 / cross afa452f2；SOURCE-MANIFEST 85/85 0 差；`execution/live-out-001` 不存在；生产账本 mtime 10/15 15:42（CREATE），readonly 未写。
- **资金帽**：最坏费用 gasLimit 156000 × maxFee 60060000 = 9369360000000 wei ≤ smoke 帽 3e13；余额 − 底线 4e14 = 1.398e15 ≥ 费用；当日已付 0、168 h 累计 70145101650000 + 9.37e12 ≤ 2e15、日帽 1e15；窗口至 2026-10-21T19:38:20Z；calldata legs=0、value 0、目标 0xfa63…9abe（预期 BAD_LEG_COUNT 早退）。
- **时效**：当日账本 bootstrap proof 仅至 **2026-10-17T00:00Z** 有效；过时须按原流程重做 readonly，不得沿用本审。
