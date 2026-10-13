[ESCALATE] OBS-LOG-CURSOR-R2首次非质量断线，未交付；同档high网络重试继续。
UTC 2026-10-13T14:56:18.872574+00:00。high9458/守护10362已退出；无REPORT-OBS-LOG-CURSOR-R2.md/manifest/本轮测试输出，只有计划与500错误，不能验收或当两轮质量交付收口。
原worker.log末AGY_ERROR code_kindgrpc/error_code2/HTTP500 INTERNAL：error_id f9d57ca7-757d-477e-a40e-c4fc8eb7c631-54；日志mtime14:52:24.100259Z。不是额度不足或本地代码测试失败。
实际源仍blob13536cd750baaeb0985f869bac88a5b29217c119/SHA2a639c3fc445fe6420cfe594dad334ac0f1f8e5f26824f94774f76c49706ea44，git diff仍483行首轮；没有新源码变化，不重复跑首轮7tests冒充R2。
二级枚举本线DATA/c112最近1h worker.log、筛实际行首AGY_ERROR，只此1条；同任务1断线，尚未达到“同任务2次或本线1h>=2”的自动codex回退阈值。
按协议不自行提前回退codex：保持因首medium质量失败升high，同R2网络重试1 agy high15007 PPID1/guard16343 PPID1，deadline15:30Z不变；旧log/report/countercheck完整保留。
若该任务再出现同类非质量断线，按13:50规则直接codex luna high，TASKS写“agy断线回退”，无需另等一级；不算新第三轮质量验收。
新retry DATA /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-log-cursor-20261013/r2/transport-retry1；spec继承所有反例/权限/限额，直接修复不长计划，不起真实HTTP或部署。正式R2报告仍原/r2供二级验。
Mac新机主源14:55:18Z同步，HB14:55:09Z/cursor52556960/lag0/gap1；U26D备份与S0/生产不改。S1-R3-R2 luna high89439/90605 PPID1仍跑，16Z截止。
