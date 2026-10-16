# T460 终态追加专项审计划（待T1J审，不是向t2下执行指令）

唯一冻结候选 af881/93；native25c5a577，入口aee69098。同一独审T458已对代码+材料+测试ACCEPT，原PARTIAL/REJECT均保留。新18键独审已真实提交，level1待T1J出具，不复用旧角色。

T1J专项审ACCEPT后，只有t2依用户v3选A原文自核是否追加。本线不取锁、不运行入口、不写账。追加须走冻结main（不调用generic append/settle/helper），先持生产probe-wallet.lock，再产生本轮只读：chain4663/latest=pending319/余额1798090000727195、原五行账本SHA caece7c1b68b6c6aa73c36eb3b694822207d99c5154d7671960765a0b2fea234、submit-audit缺席且无上链痕迹。任一不符STOP不追加。记录取锁UTC、snapshot_utc严格晚于取锁时刻与来源SHA，旧09:09夹具不可复用。T1J需明确审no-trace依据，脚本常量false本身不是receipt查询证据；本次此前未签出、无hash、nonce/余额未动与submit未调用事实须保全。

EVIDENCE_DIR精确为/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence，文件0400/目录0500，新建且不可移删改。冻结入口复制失败报告到该永久目录，再钉failure+同轮reconcile绝对路径与SHA；后续所有_load永久依赖。仅追加一次not_submitted，保留seq0..4原字节，next_nonce319，累计实费70145101650000，释放reserve9360000000000、实费0；重复入口应拒。权限/时间外部证据由t2实际runbook保全，不把代码未校验项称已校验。

追加后同冻结代码+新18键双角色在实盘机同CLI跑readonly，证明永久artifact可重载；key只stat；T1J逐SHA最终终审后才能依用户已贴原文做1次≤3e13wei smoke。readonly/live只许mode/out/ledger/lock四项不同。bootstrap2026-10-17T00:00Z到期，过期先重建当日proof并重做readonly/终审。旧native读者未迁移不得用该账本；最小sender已pin25c5但仍未获生产准入。
