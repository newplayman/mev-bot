[BLOCKED] T202 controller最后验收未完成，按一级09:55终止条款直接B收口，不再修/重跑本controller。

2026-10-15T10:04Z。47898 OS0与测试子进程不同：RUN.json实际exit1，runner.stderr第22行AssertionError；14项suite开始前退出，实际0/14，RESULT/SAMPLES不存在，不能认PASS。
- 原因是root固定driver把预期ledger SHA人工抄成58字符；实际原始prefix+suffix算得64字符SHA与capture.full_sha256完全相符，原raw没有坏。root验收脚本失误，不把它写成已证明controller业务失败，也不以机械错误为由擅自再试。
- source仍8dfa25ec24dfffb18d36f112f2f6af9870658fe851b69f1dbe286ec015a9a29f；独立review确认+3/-5 scope，已证cursor/CU片段保留；新SHA的raw3/真实告警/startup单次stop运行闸未完成。此controller BLOCKED终态，代码/driver原件保留，无新增修复。
- 根证DATA/observer-suffix-final-independent-yislpwyr/{RUN.json,runner.stderr,REVIEW.md,ROOT-FINAL-B-CLOSEOUT.json}；source与坏driver在DATA/observer-suffix-final-code-zg2vkz_7。不要拿review进程exit0或已有局部证据当试跑资格。
- 已继续本线排后任务：离线assembler非作者agy flash-high51003/supervisor51002，10:03:57Z起210s上限，OUT DATA/s1-crash-evidence-r2-independent-lq6u9c28，CONTROL DATA/supervisor-owned-crash-evidence-independent-ypi97vcm；源23b586d9，固定6TestCase隔离import，不运行会覆盖原日志的test main。三抽样明确TEST_FIXTURE，不冒充C真实≥3。
- observer保持停，付费试跑仍用户本人批；本轮0生产RPC/SSH/key/真实进程启停，R5最后209余91/24封存，5模块/日月帽/信封全未动。RH第一/Base第二，单槽仅该assembler独审在跑。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
