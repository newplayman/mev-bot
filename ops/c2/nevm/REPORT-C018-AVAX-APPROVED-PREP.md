[DONE] C018 C017预算批准已落实至启动安全前置短单；研究采集器PID待实测
时间：2026-10-13T12:10:21Z；一级/用户12:00Z批准累计cap40000→55000（账本不重置），免费两端点各<=1rps、U26D nice10/<=3GiB、单worker、14h；连续HTTP429/403第六次暂停报一级。
- 已实际只读预飞ledger仍40000、原3823134已退出、ND-F3769684存活；U26D /余21G；原来源hash与PLAN一致。
- 原proposal直接用原nc_launch会硬编码--workers2，且原Http重试max12没有任务级六次暂停，不能按新增条件直接启动。
- 已派START agy medium85566/守护87442，独立wt-c2nevm-nrf-audit-20261013；20min短单；只在新avax_resume_20261013T1200Z拷贝代码/补单worker、跨进程rate gate和坏账本failclosed，原代码不改。
- 前置mock测试必须证明5bad可继续/6bad停止、成功reset、gate跨进程持久、55k硬停及坏ledger不回零、source/config/resource条件；通过后执行一次已批准的独立后台续跑。不再求重复批准。
- 后续确认真实采集器PID/PGID/ledger_start40000、当前ledger<=55000、worker1、gate状态、14hdeadline；贴PID/守护/起点。当前85566是三级执行器PID，不冒充研究采集器PID。
- S2离线已完成且源/结果hash/退出0实测，见REPORT-C019-AVAX-S2-ACCEPTANCE.md；S3冻结数据短汇总medium89525/守护90961独立进行，不依赖RPC采集。
