unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建；产物只追加到新路径；禁宽ps/args/cmdline/environ，已知PID只查安全字段；禁止读取key/secrets。临时目录仅mkdtemp只建不删。

T232，一级17:51要求一次非作者gemini-3.8-flash-high审T045四组窄修，18min。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t045-nonauthor-high-r1-20261015T175434Z，仅OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t045-nonauthor-high-r1-20261015T175434Z/evidence-20261015T175434Z可写，原件只读。0SSH/0联网/RPC/生产锁账/签发；绝不修改资金代码。先grep/AST检查交付源与diff的禁删调用，自动清理机械替换应由作者做；不要执行会删的原测试。只读审查不是放行。测试用socket拦截，保留所有原始输出。
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
候选 ROOT/ops/c2/liq/rh-t045-rh-early-smoke-r8-second-fix-20261016T000000Z；SOURCE-MANIFEST-T045-FINAL.json SHA aa279c7a0dd4bfc1ca0f88edc6953dbb3ec11af353ca019bfdeab08a27089dc2(309项)；early_smoke46a7201d261bf9ad7c3da310df475221f9bad0cb646e04f3a327c2513623f6f9，native_wei78646f76bdc9127dd74efd32f809895712ec1370c7bf101a237d15d51dcce4e5。基线 ROOT/ops/c2/liq/rh-t197-smoke-dynamic-20261015T161223Z（R8manifest8ae31f39，组件先收但debug不可用/头==N阻断）。只读报告 ROOT/ops/t2/liq/REPORT-T045.md；授权来源以该ROOT/ops/t2/liq/MSGLOG.md最近用户本人原话为准，不能把一级解释当用户新授权，不大范围搜索。

逐条对四组diff、raw原始测试输出与当前CLI：
1. eth_simulateV1用明确N、错误BAD_LEG_COUNT+空logs强核，from/to/value/calldata同N，仍保留estimateGas/L1与签后费用余额收尾；真错误/响应缺项不是预期早退。
2. 最后head容许0..30块、头龄≤5s但nonce/balance/canonical/费用双边界仍failclosed，maxFee=min准备值,3×finalbaseFee；旧头/回退/重组/超30/超5s拒。
3. ReadRpc治理46/0.5s删除但节点健康未删；查所有跨sender_shared46遗留/qualification pin导致必死锁处；方法白名单、真实提交单路/无fallback未漂移。
4. 本地v2账本链、nonce latest=pending一致时不需要新bootstrap；断链/真实C006未结意图/nonce不匹配不得绕，用新proof时正确按日重建/累计继承CREATE实费，所有wei帽不放宽。核两角色资格、trust root、CLI ledger/lock临时隔离、readonly不读key不获取生产锁。

复制必要源到OUT新包后独立阻网跑适用测试（作者100tests不照抄）；增加最少3个有意义反例，特别动态末头N→N+1协调器到假signer边界（无key）、47logical读不再被治理帽挡、断链/nonce错不能本地账本兜底。源/测试manifest全核；缺源SHA/污染资格/预期不符一次性列全，不自己修钱代码。

交付review.json（reviewer独立标识、真实模型若能核、作者不同证明/派单SHA、精确candidate source hashes、ACCEPT/REJECT与file:line）；原stdout/stderr/exit/test名；manifest；后续实盘真实readonly最小输入/CLI/允许差异/依赖清单，供root执行（本轮不SSH、不能伪造level1或用户授权）。reviewer不应要求未来仍活PID。所有发现一次汇总，B复核第一轮不自动第二。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
