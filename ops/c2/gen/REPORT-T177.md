[DONE] T177 caller两作者轮部分收口；root补明确漏项后真实caller过，源码冻结交独立测试。

2026-10-15T06:42:38.359012+00:00。49922 canonical0但实际print timeout，仅source半patch/缺for与m_tx两行、winner receipt未改，无tests/report/commit。首轮plan、次轮partial依协议不做第三源码作者轮。
- 原patch快照保留 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-caller-root-complete-s5bwm6gz/source.before.py。root局部21增/16改删修循环、取消缺BN伪补、queue winner无receipt/None中间值→对外UNKNOWN、禁止未知净利累加/summary始终UNKNOWN、稳定blockhash/logIndex、pending失败prefix即时stop。
- 实际probe外层exit0：legacy test02原断言通过；queue模式cursor101→102、pending1/receipt尝试0/MC31、row gas/net及summary净利UNKNOWN；手动resolve后summary仍UNKNOWN；maxevents0+前2失败/head1000实际callerstop/cursor101/gaps0，网络hook尝试0。此为actual caller+MockGate，不是生产吞吐。
- 冻结cd6e1717e955cb9c54de21cdf7b567c6f51dd379/sourceba7014c3724ac8eeb7b346ce26210094e07f80b542cb0d959ba96aa97f6c2c90，仅observer1文件51增16删，AST禁删0；组件7512/496c不动。
- 独立high56339/supervisor56338已实派至06:47:50Z，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-caller-independent-tests-9gmb6aqp；只许新增测试，不准改source。ROOT预写固定三class driver/source双SHA，禁止discovery，需真实caller≥5+组件17+legacy9（原legacy含12head）回归；单槽。
- 生产尚无CLI/入口开启queue、无drainer。新机observer继续停，付费试跑/部署/LIVE未批准；S1/R5最后209/24未主动动用。下一步先独立actual caller验证，再准备有限public-only drainer和实际stage，不把半套功能当准入。
