[DONE] T264 原批准窗口有界自然释放监视已起（非第三轮agent/不改生产）

- 2026-10-15T21:48:23.725023+00:00：root前台托管supervisor PID10725/exec60885，30s一次只读SSH读取共享小时余量；截至原T263首启动+30min范围，不扩大总时窗。若到最迟物理启动时刻仍余量<60，0RPC收口报一级，不停止S0/不请求新预算。
- 原T263实际free0/paid0，无已消费次数可reset。新stage readonly-t264-20261015T2146Z独占新路径，原cf73源码与driver字节同；manifest仅新路径与时限1800→900收紧。once余量>=60仅执行一次命令，原total30min内余900s给请求，60free/4paid/API0保持，403/4xx/CF永久停/429停endpoint/不WS。
- 唯一manifest与命令 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t264-gate-release-window-xgydkony/ROOT-SEAL.json；旧路径/原件保留，无覆盖或删除。stage102文件只exclusive新建/0RPC上传回执STAGE-UPLOAD。
- OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t264-gate-release-window-xgydkony；SUPERVISE.py/GATE-SAMPLES/窗口start/stdout/stderr/结果/原件tar落盘；真实运行完成或等待截止均由独立supervisor结果触发双通道completion_wake。当前是否启动物理窗口以WINDOW-START及physical原证为准，不能以监视起成功冒称PASS。
