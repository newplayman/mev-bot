[DONE] C047 NAVI历史头寸可读性核验与HF延迟判定报告
时间：2026-10-13T17:05Z；U26D宿主机PID=2847310(nice=19,RLIMIT_AS=3GiB,exit=0)已退出，无后台残留。
- 账本继承：前置严核历史15对成对及SHA256连续seq，本次新增7对(seq 16..22)，累计22/23硬阻断阈值内(全局22/600)。
- 运行纪律：0.1rps(min gap=10.006s)，单worker，严格HTTP前reserve/fsync落盘，最大响应7956B(≤8MiB)，零4xx/429。
- Introspection确证：Query.object明确支持version(UInt53)/rootVersion/atCheckpoint参数；Object支持dynamicField/s。
- 历史版本实测：对PTB输入声明的Storage初始版本(v=8202844)发起查询成功，但返回初始空仓(user_info.size=0,users=[])。
- 当前状态实测：Storage最新(v=1046479255)将借款人封装于独立Table对象(0xabc6c3fb...，size=999634条动态字段)。
- 链上事实定性：PTB输入仅包含Shared Object初始版本，清算执行前瞬间精确版本未在输入明示；公共端点无Table点位历史时序快照。
- 规范判定结论：HISTORY_VERSION_SUPPORTED_BUT_HF_UNRECONSTRUCTED。
- 破1延迟指标：借款人破1首时无法通过公开只读GraphQL端点重构，HF首次<1→清算延迟定为UNKNOWN(禁止虚构0ms或混同Oracle)。
- 全网失败总量：全网失败PTB总量定为UNKNOWN(非全网无界扫描)。
- 关键交付SHA256：
  * request_manifest.jsonl: 62a3423559c167b3cc8f8b2efa1bc1a77c15dc10148f9d14eaa4736ea13c9df4
  * numbers.json: d0e73db34a596f9e30a68ff052cf4260f56acf8d6734bd6cb7a15cd663f3cee0
  * RUN_OUTPUT: 1c3ee50fc72db38629d5267d92bebc5cd31764c6bc882601d2ae16aa28c4d551
  * probe_hf_path.py: a91802173662529fae9b4c73a147ba1d999df31ad630eb0d38b9ada396792d2e
- 交付路径：ops/c2/nevm/NAVI_HF_PATH/{REPORT.md,numbers.json,RUN_OUTPUT,probe_hf_path.py,raw_verified/}。
