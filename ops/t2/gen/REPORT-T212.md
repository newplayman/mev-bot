[DONE] T212 GH远端资源检查阶段核验；预算阻塞继续
- resource-check-20261011实际exit0，stdout nice=10/rlimit_as=(4294967296,4294967296)，峰RSS10780672bytes。
- 只证明该检查子进程的优先级和地址空间限额，不证明全机总RSS/线程/动态freshness均已验收。
- budget-gate exit75是T211已核通知：字节累计超8GiB，新采集继续停止，不重置/不删原件。
- 主迁移worker41492/wrapper41488仍kill-0存活，无exit.json，继续原离线迁移收尾。
- 父证据gen/gmigrate-gh/parent-t212/resource-check.stdout；无新增模型/重跑计算。
- 2026-10-11T12:58:33.043284+00:00；TASKS/状态更新并notify，结束本轮。
