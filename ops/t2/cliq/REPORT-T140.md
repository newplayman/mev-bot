[ESCALATE] T140：UTC48独审只接受组件，原PASS未证明真实入口；唯一R2已起，实际预飞保持0/48。
UTC=2026-10-15T07:15:51.316410+00:00；72099实际已退出，7/7交付SHA/size核；原stdout10case/9counter、stderr0B、exit0，数字与报告一致。
独审正例run_independent_audit.py145–172传day14_override/day15_override，跳过真实locator；不能据此认实际CLI全链PASS。
根核collector.py：known_txs_14/15固定空列表，nonce_latest>day_start即KNOWN_TX_NONCE_COVERAGE_UNKNOWN；既有61probe交易覆盖未实现。
开日proof使用今天latest作为current_head，存在跨日交易时不满足冻结rebuild逐日timestamp约束；独审只测nonce不变的合成正例，未涵盖。
pipeline读取传入delivery而不钉manifest文件本身SHA；根真实运行前必须额外钉af8f/5444及collector/cache完整清单，不接受空files绕扫描。
故本轮不在发送机消耗RPC、不改冻结资金程序/信封5358/wei帽/锁/路由。mock7/10全过分别为原作者/非作者组件，不叫真实预飞。
新重要high 86441/wrapper86432/guards[86450, 86451]/hard86454至2026-10-15T07:32:52.735573+00:00：实际缓存+nonce覆盖唯一质量R2。
范围仅readonly collector/输入cache/公开CLI测试；0RPC/SSH；从已有真实原件提transaction/receipt/canonicalheader并验provenance，缺则UNKNOWN，禁把新请求伪cached或默认fee0。
若冻结程序无法表达完整历史日收口，交最小反例NEED-T1，不改钱源、不循环盲跑48帽；仍留13coordinator总<=48/2rps。
M4 high71984与cash high72032仍原07:20窗口，已有文件仍在写不提前验收；实际3/4（含86441），不重复派或新luna。
G1同75d2仍qualified n4<20；Transfercarry与identity保留原作业/原截止，未新增feed/交易/部署/节点执行。
原件：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t140-utc-intake-20261015T0715Z/intake.json；独审目录=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-utc48-collector-independent-20261015T070215Z/evidence-20261015T070215Z。
