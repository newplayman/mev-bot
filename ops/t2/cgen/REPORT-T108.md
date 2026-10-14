[ESCALATE] T108 2026-10-14T15:41:11.062243+00:00 lite 已授权首启被既有共享429闸在HTTP前拦停，停机验收符合授权

- t2已完成正确78c4lite/65ec manifest/7a05 pins/ec0b基线/授权JSON2e0e/私钥路径权限0600的静态校验（只stat未读key），按用户原文于15:33Z启动冻结命令一次。此次被既有base.drpc.org HostBanned拒绝，不是fresh失败；t2按补充授权停止不重跑、不换endpoint。
- root15:38:55Z只读SSH0RPC实核：R5 profile S1-SMOKE-EXEC-R5-20261013T1954Z/used105/limit300/余195/reserved_signingnull；newgas ledger未创建、两个STOP不存在。新gas目录仅approved-envelope-user-posted-20261014T1529Z.json，intent0/key0/sign0/send0/此次HTTP0由执行记录与budget未增共同支持。
- 共享native drpc until1791992615.1210814=2026-10-14T15:43:35.121081Z，host ban until1791992615.1204743（15:33:35落盘，600s暂停），root核时剩279.477s。不删除/清除ban、不提前dispatch、不追加链上预飞。暂停来源具体进程未独立归因，不能仅凭S0活就记S0为唯一原因。
- S0 3696337/908277都活，observer209868已停，U26D不动。RH第一/Base次，未启新worker/不占RH，observer设计仍延后。
- 证据OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-429-presocket-review-nqyfduxx/readonly.stdout/exit；t2报告ops/t2/c112/REPORT-S1-PROBE-LITE-20261014T1340Z.md已撤旧误核结论并录入当前暂停失败。
- 用户本窗补充原文只许intent前块差>3/header年龄>6的fresh重跑；“其他任何闸失败…不得重跑”。因此本次429暂停失败不在准重跑范围，二级不能自行以预算未增或到期为授权。
- 已完成可审阅补充草案 ops/t2/cgen/LITE-429-RETRY-USER-TEXT-DRAFT.md：暂停自然到期且只读确认解除后，同SHA/同RPC原命令只准追加一次，总启动上限3含已发生0HTTP启动，原142/82/195余/300/费用/STOP/expiry不动；再pause/其它异常即停。请一级决定是否交用户本人在t2贴，不向t2发开批令。

root只读自然到期监视已启动PID31370，OUT/lite-429-presocket-review-nqyfduxx/pause-expiry-watch.py；最多24样本/间隔30s/每次SSH只读两个暂停字段，0RPC/0key/0执行。只通知观察状态，不启动交易、不清ban；权限未到位不会靠到期自行重跑。
