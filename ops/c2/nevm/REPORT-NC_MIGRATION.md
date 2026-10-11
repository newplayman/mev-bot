# NC 迁移验收（c2-nevm,2026-10-11T15:37:58Z）
- T116 controller rc=0;final_raw_verification=PASS(498 checks/97 files/1,001,355,975 B);续跑 ledger 27355 起,原 deadline 2026-10-12T06:50:21Z,300000 req/8GiB 沿用。
- U26D guard 3804591 / collector 3804614(RSS 31MB, nice 10);Mac watcher 19213。数据 /home/u00/mev-research/nevm/t106_nc/snapshot_final/data。
- 速度问题:Gnosis 每小时窗口约 33 分钟,pending 70 = Gnosis 64 + Base 5 + Arc;按此速度 16h 只能做完约 28 个 Gnosis 窗口,Base/Arc 排在最后永远轮不到。
- Gnosis 已有 8h(10/08 00–08Z)数据:h07 剔 top3 后 net $0.09/h(2.15/日),远低于判据"去 top3 ≤$6.6/h 即止";一级计划判据已触发,Gnosis 不再有价值(h00-h07 日 rollup gross $23.75 / 8h)。
- 处置(二级自行,未改动原作业):在 U26D 另起 ba 作业(PID 见 TASKS)跑 Base 5 窗口 + Arc,独立 ledger/数据目录 ba_data,上限 60000 req / 2.5GiB / 15h(合计仍 ≤300000 req / 8GiB),nice 10、vmem 3GiB。
- Arc 枚举 bug:nc_arc_prepare 因公共 RPC 对 deploy tx receipt 偶发返回 null,触发裸 assert 空错误 PARTIAL_ERROR(两次均停在第 3 个请求)。已修:receipt 缺失时用 eth_getCode 二分找部署块(≤12 行),本地 45 请求冒烟通过(deployment_block 1948019,range 10000,无 last_error),已同步到 U26D code 目录;ba 作业会在 Base 之后重试 Arc。
