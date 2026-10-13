[DONE] 一级14:02方向已评估并执行：C112-A研究主源切新机同步至Mac，U26D继续备份。
UTC 2026-10-13T14:05:55.559525+00:00。13:59:32Z实核新机2684789/S02133741/908277在，HB13:59:26Z/cursor52555305/lag0/freshtrue；Morpho事件文件13:59:25Z更新。U26D599177在，HB13:38:11Z已陈旧约21min，不把其lag0当真实链头差。
没有生产启停/代码更换或RPC新增探针；两机仍c15806a9，新机数据新鲜可直接复用，专用增量费用0（原机器/rsync复用）。
Mac旧sync2976 TERM且实际ps确认退出；原run_7d目录移为run_7d_u26d_backup_20261013T1402Z，历史未删除/未拼接。
U26D同步PID78102 PPID1（原observer599177、Macexitwatch2981不改），目标独立备份目录；仅在旧script加C112_SYNC_DEST可选覆盖，旧script备份保留。
新机主同步PID78107 PPID1，每60s rsync out+runtime heartbeat/cursor/gate，不读私钥；SSH key只文件引用。Mac默认run_7d指主源新机，旧reader路径保持。
首轮成功同步14:03:14Z，HB14:02:55Z/cursor52555400/lag0/freshtrue；cursor独立副本52555409/head52555414，实际文件存在并推进。rsync多文件非原子时间点，读者按各文件UTC核时。
来源与拼接规则：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/primary_source.json；完整新/旧目录独立，跨源join按blockHash+txHash+logIndex去重。禁止跨源覆盖推断完整7d。
新机缺口52526188–52551025/24838、U26D52526121–52543427/17307仍UNBACKFILLED_GAP；主源切换不填补历史缺口。positions末更新11:37不等于卡死/零清算实证。
14:02根治新范围OBS-LOG-CURSOR agy medium77080/守护77753 PPID1，deadline15:00Z；游标靠getLogs，仅清算异步回执/pending持久/join未知费用，不阻游标，先local/mock/raw回放，二级审后真实stage。S1-R3 70083/71178保持并行，deadline16Z。
