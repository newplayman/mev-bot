[BLOCKED] R044 Alchemy首包0f94bee0根验收FAIL；未部署/未启动真实RPC，按v2已升flash-high修复。
原worker49909正常exit0、tracked clean；代码提交0f94bee017c1d292c59374cacb1968b1626e7dad。
根实跑python3 tools/test_r044_gate.py：11/11 PASS；test_r044_acceptance.py：10/10 PASS，但实际实现有阻断。
B1 bridge首次poll设window_start，未与engine bootstrap后的有效观测窗口同步。
B2 coverage缺窗口回落state_updates作分母，分子未裁剪窗口；日志有事件块不能冒充全链处理覆盖。
B3真实bootstrap_job_counts字段jobs_ok/jobs_failed，被错读为ok/failed；13/3409输入被解析n0，正确n3422。
B4 gate账本save/load失败except:pass，预算持久化无法failclosed；需要并发锁存/秘密异常反例补测。
根不采信fake自判PASS；证据T001/R044-ALCHEMY-FIRST-REVIEW.json。
按v2 genuine failure1：新独立树liq/r044-alchemy-high，agy flash-high，40min，失败1。
worker 52498，wrapper 52497，独立守护 52499，截止2026-10-10T18:32:17.912262+00:00。
范围仍只离线开发/fake测试、不SSH/不读取env/不连接真实RPC；不修改原冻结包和二进制。
修复后根验收→Ohio新目录核SHA→900s冒烟→PASS先notify一级再2h；失败或429/超预算停。
