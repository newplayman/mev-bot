[ESCALATE] T180 固定37项原件通过；paid profile失效静默回退实证修复，新38项独立high在跑。

2026-10-15T07:08:36.911181+00:00。69147 canonical退出0、run.returncode0、原始37测试0失败0错误（6 caller/17组件/9legacy/5CLI，legacy内12head）；driver SHA585c1cff与ROOT-DISPATCH一致。原source c3c24269，scope限离线，原件 observer-cli-final-pinned-review-ljb3rttf/ROOT-ACCEPTANCE-T180.json。
- 新发现：main显式--drpc-paid-profile装载None后仍构造公共Gate/run。0RPC真实main+真实缺文件loader，before gate1/run1→after SystemExit2/gate0/run0，DATA/observer-paid-profile-entry-guard-8t5n7phx/ROOT-REPRO.json。未认定历史生产事故根因。
- root仅main加2行None→parser.error；新增20行反例真实loader、Gate/observer/key均未调用，单测1/1/0.006s/outer0；AST源/测试禁删调用0。提交252113d7c2572d7e3036bf7e9a4c6543be6f6e5f，source 26dec2d7947372a62b56893ffa94c023a0e3baa71c34965d84473772b778b3a1，test 2ec997216a4bf747ec78103abfcdede73cf06e631d121dd084fd0cb30a7a5c6c，WT DATA/observer-pending-caller-integration-lvkq6av8/worktree；计费核心/预算未改。
- 独立agy flash-high worker79385/supervisor79384实际已派（本线单槽），截止2026-10-15T07:11:09.366118+00:00，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-entry-independent-5xwjktgh。ROOT固定driver SHA6690f03d238f02d6a2d9129b01a5d1e34d3b585bce31514b630310329700997b，只运行指定4class6+6+17+9=38，无discovery，无源码改写。待原始38实跑验收，不先报PASS。
- 新机observer仍停，未触生产/付费/key/RPC；R5最后已核209/300余91、24预算未主动动用，非现时新核。队列尚无drainer/真实实机stage验证；S1 crashstate与新鲜observer前置未补齐，LIVE不放行。独审后整理最新head/全成本/部署前离线证据，生产重启仍须单独批准。
