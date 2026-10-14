[DONE] T080：一级04:53Z批准 HB-only 已精确部署3593900→3861218/e8，原4fb7保留；10min独立监视13545运行至05:05:17Z，尚未宣称验收PASS。

实际 UTC 2026-10-14T04:57:42.424742+00:00。应用前 SSH 实核3593900/4fb7、--no-key2；扫描/proc未发现sender.py/prelaunch_check.py/reconcile.py，R7仍仅代码测试，未实际冒烟。保护S03696337/908277与S0脚本/S1冻结config+manifest SHA前后吻合。
原文件保 /home/ubuntu/base/c112/observer/backups/observer-hb-deploy-effc9bdcb0634d4ba096252401fe2f5c/original.py，原参数/前后cursor、HB、共享pause、gaps存before.json/original-args.json。新源SHA e8c1fbf7c1643f5fb0d7009634fbad039d585019c5da8e15a327487d5c7cafcc，控制器只该精确observer PID；不改cursor/速率/预算/S0/S1/U26D。
部署前HB02:51:59/块52574735，data_fresh=false；cursor52576764仍推进。部署立即after为旧进程退出时最终HB04:55:17/块52576765/缓存head52578494/lag1729，不能当当前真lag。新observer继承状态，gaps=1/missing24838未抹零。
最新只读采样 2026-10-14T04:57:32.414431+00:00：3861218 alive=True，HB=2026-10-14T04:57:22.435665+00:00 /age=9.979s，cursor=52576794，gaps=1；这是阶段证据不是10min完成。
守护13545从真实部署时间计固定600s，截止05:05:17.638706Z，每10s只读采样；初30s作为进程启动窗口记录原HB，之后 age必须[0,30)；cursor不得倒退且期末必须推进、gaps SHA/行数不增、完整暂停窗口dispatch/observer_attempt增量=0，否则授权回4fb7并通知ESCALATE。监视前约40s有apply立即核与同步替换，未冒称每秒连续全覆盖。未加链RPC，真实当前head/lag UNKNOWN。
原Mac sync30591已随旧PID退出，首次更新脚本前精确ps断言因此停止，未误kill其他PID；后只原位改3593900→3861218，detach新sync13540，primary_source.json同步sourceSHA/PID。monitor回滚时也同步新的observer PID和同步器，所有新增账/证保留不删。
收到转发旧3593900 exited为预期，不重启旧PID；源e8新进程与只读监视为真，不仅依据通知。根证 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-hb-deploy-effc9bdcb0634d4ba096252401fe2f5c/apply.stdout/stderr/exit、protected-pins、samples.jsonl、read-*、sync-script-before/primary-before/monitor-pid。
FREEKEY顺序已按本轮批准收紧：先HB10min过，再把已准HB补丁应用到adapter交付，使最终集成源以e8为基线；core044d7d9e仍冻结，集成全测/独立复核后才试跑。HB10min失败则回4fb7并停该接入，不偷偷使用4fb7部署FREEKEY。试跑回滚目标仍为一级预授权4fb7。
R7代码worker91099已退出、t2-c112验收接续；未签发授权。adapter agy medium2333/guard2329仍跑05:20Z；全待办在执行/10min窗内，收到完成立即验。
