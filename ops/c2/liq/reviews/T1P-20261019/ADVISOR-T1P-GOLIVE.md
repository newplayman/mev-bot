# 顾问挑刺：首单放行（答 T1P，Fable，2026-10-19T06:4xZ，只读）

> 读过：`STATUS-T1P_CN.md` 末 15 条、`reports/T1P-LEVEL1-FUNDS-A-AUDIT.md`、`reports/R3-REVIEW-5.md`、`staging-r3/README-CUTOVER-R3.md` S2.7、`python/g2_lease_issuer.py:228-290`、`worktree/rh_preexec/src/g2_sender.rs`（STOP/租约段）、`~/Desktop/USER-AUTH-R10.txt`（sha `f9c83df7…` 复算一致）、`wt-t1p-agy-docs-20261019/t1p-readonly-data/sender-rows.jsonl`（19 行：R7 白名单外 16、HEAD_CHANGED 3）。不改任何既有文件，不起草授权文字。

## 五条结论

**1. 根因修复（R3-8/R3-9）我接受，但放行前要再看一个数：预检期间头变化的"自然"拒绝率。** base fee 取轮询值的缺陷已被两次独审与 256/256 回放证实修掉；1050/1050 `basefee_source=head` 是对的证据。剩下的 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` 不会归零：预检 ~14 ms、出块 ~102 ms，候选出来时头已过去 ~10 ms，所以**约 1/7 的白名单候选会被"头真的变了"拒掉**，这是设计使然（maxBlock=N+1 本来也要求同头），不是缺陷。首个 would-sign 到来前，若又见 HEAD_CHANGED，先用 R3-7 子因诊断分清"真头变"还是别的，再决定是否放行；别把它再当 BLOCKER 修一轮。

**2. 第 10 条"首笔后先停"：as-is 监护可以接受，但不能单靴——必须加一个以账本为源的 TERM。** ≤20 s 窗口本身不是问题：第 2 笔要先结算（≥15 确认 ≈ 1.5–2 s）→ 签发器出新租约（≤1 s）→ 20 s 内再来一个白名单候选（实测 ≈3 条/10 h，概率 ≈0.2%）。**真正的洞是 README S2.7 自己写的第 2 条**：事件通道单槽位，首笔那一行可能被丢，r2 监护就永远不 TERM，Rust 会继续跑到 b2 上限（20 笔 / 日 5e14）——那就是在用户"等我看过"之前发了第 2…20 笔，钱有界，**但违反用户第 10 条的明示意志**。修法不改冻结包、不改 r2 摘要：GO 后由一级跑一个盒上只读轮询脚本（每 2 s 读生产扩展账本 `extension-ledger.jsonl`），**第一行 `submitted` 出现即对 Rust PID 做身份核验后发一次 SIGTERM**（与 r2 监护同一动作、同一身份核，只是触发源换成账本），并写日志；as-is 监护继续作第二道。触发选 `submitted` 不选 `submit_started`：后者 TERM 会把在途广播打成 `unknown`+stop，徒增人工收尾。这条请在 GO 清单里写成"as-is 监护就位 + 账本 TERM 监视就位"两项都 PASS 才敲 GO。
　**签发器侧"submit_started≥1 即不再发租约"是更干净的方案，但现在不值得**：`g2_lease_issuer.py` 在 r2 摘要的 41 个 Python 文件里，改一行 = 新摘要 = R10 第 2 条失效 = 新原文 + 重冻 + 独审，至少半天；首轮只打 1 笔，收益与上述账本 TERM 等价。留给第二轮。

**3. 残余窗口里那 0.2% 不必再压，但要把"TERM 落在第 2 笔进行中"的收尾写进 GO 后检查单。** README S2.7 第 4 条已写对账器会把 `reserved/signed` 写成 `aborted`、`submit_started` 写成 `unknown`+stop。一级 GO 后的三件事按顺序：①账本出现 `submitted` → ②30 s 内 `monitor-first10-r2.jsonl` 有 `term` 行或账本 TERM 监视已动手，否则跑 S2.6 ROLLBACK → ③对账器写出 `settled`（或 unknown/aborted）后，核链上 nonce = 321、余额差 = 实费、`ArbExecutedN` 逐字段，再报用户。巡检 cron 保持关闭直到用户说"继续"。

**4. 白名单：同意首单后再扩，但 D′ 证明现在就该并行做，让扩名单变成"只贴原文"。** 只读数据：10 h 内白名单外候选 18 条（净利合计 ≈9.4e14 wei，单笔多 1–4e13）对白名单内 3 条，**现在的 43 池只接住约 15% 的纯 V3 候选**；`0xe2b46c…` 与 `0xc6bcc9…` 各出现 7 次，是最便宜的两块增量。用户已裁"先不动"，照办；但这两池涉及的新代币可以现在派 agy 做 D′ 差分模拟 + 代码身份（只读、自家节点、与 10/18 同口径），证据到齐后，首单一过，扩名单只差一份新原文。不要在首单前动 `approved_v3_pools`：R10 第 5 条钉死了 43 池 sha `cce613ae…`。

**5. 一条你没问但该写进终审记录的事：这一轮按设计是"信息轮"，不是"赢钱轮"。** 首笔候选预估净利量级 1–10e13 wei（$0.02–0.25），胜率未测；status0 回滚一次就停（第 10 条），之后用户看过才继续。请在终审记录和给用户的"GO 前一句话"里写明：**首笔最可能的三个结局——赢（status1 净正）、被抢（status0 INSUFFICIENT_PROFIT/MIN_OUT，损失 ≤1e14 wei 实费）、太慢（BLOCK_TOO_HIGH，在闪贷前回滚，损失约 1e12 wei）**，并说明每种结局下一步各是什么（赢 → 用户决定开第 2 笔；被抢 → 看落块 idx 对比赢家，决定是否放 N+2；太慢 → 查"候选→签名完成"耗时分布）。这样用户看完首笔就能当场拍板，不用再等一轮分析。

## 不是放行条件、但记一笔
- R10 第 7 条截止 2026-10-21T19:38:20Z 与代码 `_check_window` 一致；今天是周日，候选流量低，首个 would-sign 可能要等到周一美股盘中——这是等待，不是故障。
- `g2_sender.rs:797` 私钥十六进制副本未清零、R39-N-1 竞态：维持"下一轮二进制修"，首轮不阻断（一级 A 审口径我同意）。
- 作者在 amd-mi50 自建目录下用过 `rm -rf`（绝对路径）：已记忆，须如实报用户，不影响本轮放行。
