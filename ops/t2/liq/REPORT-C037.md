[DONE] C037：恢复长录制、共享账本跨日重建、C020 演练直验

- UTC 日期：2026-10-13。未激活 C020、未加载签名密钥、未签名或发送。
- 长录制已先恢复：accepted `root-launch.py` SHA `9cba48e7d20999b91086db07a6a7eafe7574431b171941843c8a27ebc6d71ec9`；wrapper/runtime/sidecar PID `2157992/2157994/2157997`；目录 `/home/ubuntu/ohio_research/c020-t033-20261013T0427Z/recording-fallback`。首个 gz 从 35,345 B 增长，复核时 2,154,271 B，3 秒增 25,612 B。因最初隔离包缺少已接受 recorder 模块，按原 SHA 从 accepted pack 补齐；未改 accepted 源。
- 共享账本重建使用已审 `r046_runpack.stage_budget_ledger` 和同一 carry/closure/validation 输入。路径 `/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/output/budget-ledger.json`；前 SHA `82dfa09afce4195f9933c7af4a952d775c16553ad80ddafe0695df554a16c4c1`，后 SHA `02bdfef04b55f3a848dc21088c14665c5e6eb62530daa83fa2f82cea34afc430`；through `2026-10-13T00:00:00Z`，coverage complete。
- 预算：carry `$0.0627742242384663010`；共享 journal `$0.0011714409657720`；合计 `$0.0639456652042383010`。carry SHA `fa6809876ad0ca94346283a2f36604d98700343e79a3bd968e072e98d673750a`；journal SHA 前后均 `83fe87685132ba94a9604ee7444be5e01bb7ef9b6aea72231fdbc4168d10d05f`。
- C037 修改：`c020_controller.py` 对 live ledger 执行 UTC 日期、runner 校验、SHA 及 carry 直验；`--rehearse` 另直验 live config/fund config/journal，并逐项校验暂存锁、ledger、journal 快照、controller/fund config 路径及 SHA；激活预算闸对非当天 ledger fail-closed 并提示重建。控制器 SHA `ff044a63a68793b2732d2610f3cfe82c2199334574fa6b6737a64770cc9be20a`，远端隔离 workspace SHA 一致。
- 新机隔离 rehearsal `/home/ubuntu/ohio_research/c020-t033-20261013T0427Z/c037-rehearse-r2`：`REHEARSAL_READY`，33/33 闸 PASS、0 FAIL；20/20 路由 `authorized=dispatch=rh_official`；live ledger SHA 与累计额 PASS；暂存 lock/ledger/journal/config 直验 PASS；nonce 257/257；共享 journal SHA 未变；signing=false、broadcast=false、external_feed_network=false，停在 execute 前。
- 回归：`pytest -q ops/c2/liq/tests/test_c020_controller.py ops/c2/liq/tests/test_c020_production_e2e.py -k 'not real_cadence'` → `49 passed, 1 deselected in 3.05s`；`git diff --check` PASS。
- 未触及 `~/rh`。本报告仅记录状态；未提交代码或改动其他工作区文件。
