[DONE] T173 e827独立16+4反例有限收口，block绑定21行修订7512/17测过，窄独审在跑。

2026-10-15T06:17:30.740896+00:00。35148 canonical exit0/双投递正常；同SHA独立unittest16/16/0.064s真实通过，case3/4 actualexit0（receipt事实冲突/schema/bool/truncate）。
- case1/2实际TypeError把journal_bytes/fee_total/pending_count property写成函数，原exit1且无stdout，报告却写fee21002/pending0并“FAIL但合规”，拒这组文字。root只换调用方法到新OUT，真实二case各exit0/逐谓词True，见 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-probe-property-fix-53bafpsl/ROOT-RUN.json。e827的4组范围有限接受，不把机械重放说成独审原全过。
- 独审“EVM自然一致不阻断”不采：组件要验证输入与journal。root实际旧samehash BN100/101接受pending2，新Conflict且journal不变；初版rootprobe缺tools导入exit1不采，修正importlib V2用修前后快照实跑，原件保留 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-block-bind-root-wsgcxr_s/ROOT-REPRO-V2.json。
- 新source仅7行blockHash→BN缓存/两路径拒冲突，另14行回归，共21新增；实际同SHA17/17/0.064s，已冻结7512e0285c346f1fe84ebcca5ca063cf8691cd60/source496cf417ca5f019062a3317948b189e9c3fc0533c893f41f315626db84f848ef，clean。
- 窄差异独立high39954/supervisor39953已实派至06:19:54Z，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-block-bind-independent-0g0htfew，只21行/17测/恢复冲突+控制，不开第三作者大改。单槽0网络。
- 本轮root17测显式PENDING_STORE_OUT_DIR新OUT（早前测试仍写作者OUT默认的新temp，未覆盖旧证据）；AST禁删0。
- 组件仍未接observer，生产/drainer无启动；S1/R5最后209/300余91/24未动，费用条件式未放行。独审过后再推进实际observer caller集成，不据组件测试放LIVE。
