[DONE] V2-V005归属/依赖已按只读范围核实；“旧脚本被清空”未获证，出生时间支持本次N2新建空文件。原版SHA未找到，未恢复或编造文件。
UTC 2026-10-14T00:08:00Z。调查对象AMD /data/stage/liqr2-n2-20261014T0001Z/evidence/run.sh；只读SSH d3-111-claude，无节点或生产变更。
归属：N2自报首次tar来源本单wt-liq-r2-next-n2-20261014；stage birth00:01:15.756、evidence birth00:01:15.791、tools/audit10 birth00:01:17.402、before.sha birth00:01:28.396；run.sh birth=mtime=ctime00:01:29.234/inode61476485/0B。
错误原输出bash rc: unbound variable，发生cat>evidence/run.sh非引号heredoc扩展。现有tools/audit10本就是源WT git tracked证据，经本次tar创建，不能用它证明tar前已有他人目录。
裁定：属于本次N2失败staging的强证据；未做写前目标不存在检查是流程缺陷，仍记V005。但已清空旧文件/覆盖他人任务没有证据，纠正T038及此前TASKS的疑覆写结论；精确tar前状态仍无快照。
依赖：可见ps参数按stage路径过滤0命中；可读/proc/PID/cwd逐PID核0命中（不读cmdline）。d3 crontab-l及可读/etc/crontab/cron.d0命中；system17/user1 timers关联18服务ExecStart/WorkingDirectory全读rc0、配置路径0命中。
边界：787次cwd读取失败，复采739内核线程样式，其他UID不可读/瞬时退出仍有限制，不能宣称所有不可见进程绝无依赖；未读取其他用户私有crontab。已查范围无在跑/定时依赖证据。
Git：远端stage无.git，rev-parse128；源WT git ls-files run.sh不跟踪/exit1，git log --all -- evidence/run.sh空。stage before.sha、SHA256SUMS、runtime manifest、final bundle manifest及对应本地清单均未找到run.sh原SHA。
备份已执行（一级本条允许）：/data/stage/v005-zero-backup-20261014T000616803487Z/run.sh.0B，0B，SHA e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855；备份后原路径SHA同且逐字节未变。没有可核验原版，所以恢复未执行；恢复前后均为空文件SHA，不把未恢复说成已恢复。
证据三个v005-*.stdout.json及manifest在 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r2-next-dispatch-20261013T2359Z。未经验证任何脚本不作为恢复内容。
N2后续唯一新stage /data/stage/liqr2-n2-20261014T0002Z-7e31，以不存在检查+mkdir失败即停；所有后续spec补强唯一路径/空目录检查，原stage冻结留证，不删除/复用。
N1/N2/N3原00:16Z截止不变，N4与零发送配对影子待首槽位接续；LIVE关/未签发/未新增feed。此DONE仅归属调查，不是V2_READY。
