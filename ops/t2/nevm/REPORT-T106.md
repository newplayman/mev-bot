[DONE] T106 — 用户12:25算力迁移指令已落实到有界准备任务
UTC 2026-10-11T12:23:34.736041+00:00；适用nevm外部API→U26D，不用RH家庭节点/实盘机。
- 实际SSH u26d BatchMode只读预核：hostname U26D，MemAvailable9759MB，磁盘31GB，python3/rsync已有。
- Mac实际RSS：N-C子window约22MB，N-D约18MB，NG_GAS约17MB，AlphaLend子脚本约8MB；codex会话按新规仍留Mac。
- N-C属批量RPC仍需迁；nc_launch manifest可自动续跑、共享requestledger续计，没有--resume参数。
- census无checkpoint signal handler，不硬杀当前window；准备正常window结束后的launcher安全停/状态保存/最终同步方案。
- 实派独立MIGRATE_T106 luna medium45min准备、子集预同步/映射/守护与dryrun脚本，不自行长采。
- 实际executor35839/runner35836/watcher35837已ps核，截止2026-10-11T13:07:57.006195+00:00。
- worker只SSH用户明确授权u26d/本任务研究目录，不读secret/env值，不Alchemy，公共免费端点保持。
- 远端nice10，单作业<=3GiB/nevm预留<=3GiB；全机6GiB/10GB需共享守约，N-C旧RPC300k/8GiB/deadline不延。
- 禁删仍有效，rsync无--delete/--remove-source-files；原Mac数据不删除，不复制整库/secrets，不动生产/账号/cron。
- N-D是轻量周期采样可留；进行中不可续跑Sui当前步骤完毕再迁，新派heavy adapter按U26D准备。
- 迁移尚未完成，N-C目前仍Mac；准备交付到达后二级验脚本、自己起长run并挂Mac SSH PID守护，不宣称远端已采集。
- TASKS/状态板/EXECUTOR_STATE登记位置纪律；gen迁GA4/G-H不属本线，不碰他人进程。
- 应用multi-vps-orchestration技能整理自包含远端spec；执行权限来自用户本轮，不是技能文件。
- 派完结束，不轮询。
