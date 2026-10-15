[DONE] T169 独立receipt设计收口，离线有界PendingStore组件已实际派出。

2026-10-15T05:55:29.493303+00:00。19733 canonical exit0/双投递正常，REVIEW.md真实存在；同源码1199/1408同步receipt、1206–08/1409–14缺L1默认0、1491cursor顺序与方向对应。
- 接受分离有界drainer、pending fsync先于cursor、resolution按tx去重/UNKNOWN不纳净利、容量耗尽停机留证；均为设计要求，非当前已实现。
- 拒独审无测量的RPC“1–2s”与“完全零等待”字眼，4s只是调度间隔非阻塞时延保证。主observer仍有MC3/磁盘阻塞，不能据此称fresh全部PASS。
- 不再论文轮；新scope独立纯本地PendingStore代码+6反例，agyhigh21925/supervisor21924（重要持久化任务，非真钱）实际派出至06:01:08Z，单槽不占RH。OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-store-code-a2752vas，独立WT其/worktree、分支codex/observer-pending-store-a2752vas，父55617e09。
- 只准两个新文件observer_receipt_pending.py/test_observer_receipt_pending.py；默认1万pending/64MiB日志，append-only/序号/锁/fsync/坏行拒、同tx费用一次、L1缺失未知、恢复幂等/达限停。模块不读key/不接RPC/不起线程进程；先过组件测试再接observer，不把组件测试称真实caller通过。
- 未改2k行生产observer/付费闸/S1；未启动生产drainer或服务。R5最后209/300余91、24未动、新机observer仍停；T167一页设计已交，试跑仍需另批。
