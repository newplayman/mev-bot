[DONE] S0批内进度R2两轮部分接受收口；本地研究证据保留，持久性未完全证明，不部署。
UTC 2026-10-13T14:05:55.559525+00:00。三级high37599（medium首轮实际失败后升档）/守护38026已退出。
独立WT wt-gen-s0-batch-progress-20261013；二级独立unittest26项/1.068s/OK，原stdout在/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-batch-progress-20261013/r2/parent-tests.log。
已核空pending恢复提交/坏JSON journal本轮归档exit2/互斥单writer HB及进度字段/禁止unlink/429与2400暂停分离，四条非空candidate/cache断言存在。
源s0_candidate_loop.py blob54dbb78243a11d86a168885e5a842675f2b66568 SHA18a983d38e63120ba912b1d99f3f0fc10fcdacae09a6d6d52631a7d4031b0d9a。
test blob11cc68b64c46c8aec939d4a34eb0308f1c8713da SHA28f9b8c22ed3c79cdbf0d045a21495fc3dac66b03658f470c0077e67cd6b5ffa。
watchlist blob345805c12a7f1952299a4826b7ccb169fba0b469 SHA731d50c17372d889bf1938a7f4665aa925221329b1cbdcb8b18a698cc5a46e90。
残余二级实反例：processed999/read1/pending空仍被接受；坏candidate半行被吞作无fingerprint；fsync OSError被吞；record_rpc_attempt在锁/dispatch之前，只能叫request入口时间。
未证：完整6生命周期exactlyonce（测试名不代表6点）、journal版本/count约束、cacheappend后崩溃恢复不duplicate；归档坏journal只本轮failclosed，后续restart无持久blocked闸。
反例raw：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-batch-progress-20261013/r2/parent-review/residuals.json。合并整体1696新增行会把未过持久性代码接入默认入口，本轮保留独立候选与证据，未合生产依赖源码；不第三轮同spec。
纠正worker报告：checkpoint文件数40不是processed成功仓位40，不能用于exactlyonce证明。
生产13:12只读：2133741/908277/2684789在，候选13:09HB明确hourly2400暂停；不是卡死、不重启/绕预算，offset130672/168行未改。
