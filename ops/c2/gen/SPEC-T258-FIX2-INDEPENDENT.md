禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录用 tempfile.mkdtemp() 只建不删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

T258：非作者B类第2复核轮，同T253任务续修fix2；档1/model gemini-3.8-flash/effort high。原独审误判R1全PASS已纠，禁止继承判词。实际执行不只计划；20min。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-t258-review-jz3lyppe；冻结cf73eb9bc。OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t258-fix2-independent-omcr4mdg。不改业务源码，不提交，不访问生产/网络/RPC/key。只写OUT独立新文件。
原规格 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/gen/SPEC-SCHEME-A-T250-TIER3-DRAFT-CN.md 和 SCHEME-A-SCOPE-T234-CN.md。一级已批s0_pipeline.py仅报价客户端选择点加白名单；核完整830e73687→cf73及fix2 95d→cf73，仅实际白名单。原作者 OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t250-tier3-sonnet-fix2-out-20261015T205746Z 是待核材料。
关键：R4按实际客户端对象判身份，public对象即便label paid启动拒，未知对象拒；不可用duck type/可伪造provider字段冒充；PaidRouterRpc仅经build_paid_rpc真实profile/既有frozen router/core校验才paid。R5 S0 CLI/pipeline真正接付费报价client，而非仅切cap12；公共原≤2、冷预热paid only/day≤60原口径，四冻结fee模块字节不改；physical先记账后发，不新增paid方法/日帽豁免。profile缺/坏/错误proof/不可用时不回public当paid，未知即拒。不得新key读取路径或在mock碰key。
R6按真实1.4rps假时钟，≤6s出carrier，否则UNKNOWN。一级算7串行public1rps=6.04s>6恒UNKNOWN、paid1.4下界3.57s；独立以真实请求数/dispatch时间/RTT核这些数的适用范围，不能用0.01s无延迟mock充真可达。加/核rtt .405边界，上界断言与源一致，过界仍拒且sign/send0。保持3块/6s/30s/身份/STOP全闸。
执行固定driver /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t250-tier3-escalation-_3e3vfw0/FIXED-TEST-DRIVER.py 参数CWD与OUT新run目录，期望102条但以实际计数为准；封网络/子进程，不跑discovery。原T253 root复现/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t255-route-proof-t5o0klq5/RESULT.json定位paid标签走public缺陷，必须验证修后反例启动拒。
先防删扫描脚本+diff；抽≥3raw与场景，真实旧raw /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t253-fix1-independent-a_8utoi8/SAMPLES.json，缺vault/scale仍UNKNOWN；T254新真实原证 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t257-t254-audit-39zeukjn/remote-snapshot（如能用，275raw与30市场字段，缺blockhash/codehash不得伪造）。synthetic必须标记。
交 REVIEW.md、RESULT.json、SAMPLES.json、固定driverstdout/exit、源SHA/git status/范围扫描。每项source line与反例原输出，未知如实。review结论由实测判据生成，交不全先写部分报告。第二轮残余报root不自行第3轮。
