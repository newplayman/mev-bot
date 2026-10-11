# NC 迁移验收（c2-nevm,2026-10-11T15:37:58Z）
- T116 controller rc=0;final_raw_verification=PASS(498 checks/97 files/1,001,355,975 B);续跑 ledger 27355 起,原 deadline 2026-10-12T06:50:21Z,300000 req/8GiB 沿用。
- U26D guard 3804591 / collector 3804614(RSS 31MB, nice 10);Mac watcher 19213。数据 /home/u00/mev-research/nevm/t106_nc/snapshot_final/data。
- 速度问题:Gnosis 每小时窗口约 33 分钟,pending 70 = Gnosis 64 + Base 5 + Arc;按此速度 16h 只能做完约 28 个 Gnosis 窗口,Base/Arc 排在最后永远轮不到。
- Gnosis 已有 8h(10/08 00–08Z)数据:h07 剔 top3 后 net $0.09/h(2.15/日),远低于判据"去 top3 ≤$6.6/h 即止";一级计划判据已触发,Gnosis 不再有价值(h00-h07 日 rollup gross $23.75 / 8h)。
- 处置(二级自行,未改动原作业):在 U26D 另起 ba 作业(PID 见 TASKS)跑 Base 5 窗口 + Arc,独立 ledger/数据目录 ba_data,上限 60000 req / 2.5GiB / 15h(合计仍 ≤300000 req / 8GiB),nice 10、vmem 3GiB。
- Arc 枚举 bug:nc_arc_prepare 因公共 RPC 对 deploy tx receipt 偶发返回 null,触发裸 assert 空错误 PARTIAL_ERROR(两次均停在第 3 个请求)。已修:receipt 缺失时用 eth_getCode 二分找部署块(≤12 行),本地 45 请求冒烟通过(deployment_block 1948019,range 10000,无 last_error),已同步到 U26D code 目录;ba 作业会在 Base 之后重试 Arc。
## 更新 2026-10-11T17:18:00Z:远端 guard 崩溃(非 collector 故障)
- 现象:Mac watcher 19213 在 16:40Z 看到 U26D control/status.log 写入 STATE=EXIT rc=1 reason=collector_exit 后尝试回存,因缺 return_sha256.json 失败(rc=1),发出 [BLOCKED]。
- 复核:collector 3804614 仍存活(2h05m,RSS 22MB,nice 10,继续跑 Gnosis h10+);真正退出的是 guard 3804591。guard.out 末尾出现 `du: cannot access .../request_ledger.json.part`(采样时撞上 ledger 原子替换),pipefail/set -e 使 guard 崩溃并误记 collector_exit。
- 影响:collector 仍受 nc_launch 自身 max-hours(截止 10/12 06:50Z)、max-requests、max-bytes 约束与 ulimit -v 3GiB,风险有限;但失去 guard 的 RSS/磁盘监控与自动回存。部分回存目录 nc/t106_return_20261011T141121Z 已创建但未校验,不作为断点,不删除。源数据 SOURCE_DATA 未被改动(ignore-existing 合并发生在校验之后)。
- 处置:不重启 collector;新增 guards/guard_nc_main.sh 轮询 collector 退出并通知;collector 退出后由二级手动做回存+SHA 校验+与 ba_data 合并汇总。guard 竞态 bug 记入待修(下次迁移前修复)。
## 更新 2026-10-11T22:30Z:主作业/ba 退出与回存
- 两作业均于 21:00–21:04Z 因 U26D 出网中断(eth_getTransactionReceipt 重试 12 次耗尽)退出,非预算/截止;21:55Z 出网恢复。
- 主 collector 完成:Gnosis 10/08 h00–h13(14h)+ Base 10/10 00 窗;ba 完成 Base 04、08 窗;Arc 未跑(枚举 3 请求即停,已用二分兜底修复,待续跑验证)。
- 回存 → onchain-research-data/nevm/nc/t106_final_20261011T2200Z/{main,ba}:main 文件数 165、字节 1,257,972,663 与 U26D 完全一致;ba 因续跑中(base_16 在写)文件数暂不等,作业结束后补同步。
- 读数(去重/去 dust/去 top3 失败 gas 后日化 trimmed 净):Gnosis 各小时 ≈\$0–975(仅 h11 一小时偏高,其余 <\$100,14h 汇总远低于判据);Base 00=\$5343/日(top1 0.29)、04=\$4911/日但 top1 0.99(单 bot 且 suspect 错价)、08=\$720/日(top1 0.14)。Base 待 top-20 手验(NCV)再下结论。
- 续跑:U26D PID 1174458(run_ba2.sh,上限 100k req/5GiB/12h)跑 Base 16/20/12 + Arc。
