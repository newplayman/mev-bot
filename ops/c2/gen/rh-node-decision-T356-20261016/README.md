# RH 10/19节点证据首版（T356）

状态：统计脚本本地验收通过；原始窗口2026-10-16 09:59:07.702–10:54:36.264Z，不足6h。没有节点留/关或真钱放行结论。

- 可续算脚本（只接受同一095907Z run及冻结tax清单）：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t356-hourly-accepted-o7jzocdi/engine/continue_stats.py
- 脚本SHA256：5ab8dd0b3784ada2ebd59752e1f3df84d3152701a896666576762fcac28f407a
- 固定真实CLI driver：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t356-hourly-accepted-o7jzocdi/engine/run_boundary_tests.py
- 首版完整输出：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t356-hourly-accepted-o7jzocdi/engine/run-f74r_xni/raw-positive-fivvvj6y/cli-output-5h36ce7p
- root验证新运行：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t356-hourly-accepted-o7jzocdi/engine/run-f74r_xni，11真实CLI边界符合预期；原145项SHA核验全同。
- 原输入SHA manifest：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t351-node-decision-hourly-s_mgo505/SNAPSHOT-MANIFEST.json
- 执行示例：python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t356-hourly-accepted-o7jzocdi/engine/continue_stats.py" --snapshot-dir <同run新完整或已标prefix的快照目录> --manifest <对应新manifest> --tax-file "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t351-node-decision-hourly-s_mgo505/config/observation_allowlist.json" --out-dir <外置盘唯一新目录>
- 只在Mac/批准的研究目录续算已有日志快照，不在生产机跑分析；需要新远端读取由root按当前授权做，脚本不连网络、不读key、不动进程。
- 非税只是TRANSFER_SCREEN观察证明；gas为REVM估算，净值非真实现金，USD/20真实尝试/落位UNKNOWN。不能据6条样本或head时差判断节点收益。

见 FIRST-HOURLY.md 与 FIRST-HEADLAG.md；源窗口不同文件10:54:36–49Z分别取，非原子全run。
