[DONE] R043 探针线收口：R042一级已验收成果合入，链名Base改为RH；R040c失败证据交审并停止；低成本待命。
R042来源 d16b379cd90fdcf206145b463f3cdd0c955a2d36；根复算32唯一nonce、全部N+1；下一块平均总交易数R038 4.0→R041 6.2；归一化idx p50=0.50；94前序交易同池1笔。
抽样/回归命令 PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tests/test_r042_block_position.py，实际5 passed in 0.01s。
一级裁决：idx后移由下一块更拥挤解释；整秒区块timestamp无法测毫秒feed/出块时序；同hash双路入口无法判断。不再引入开盘假设。
成果 REPORT-R042-WORKER.md、tools/r042_block_position.py、tests/test_r042_block_position.py及T001/R042-EVIDENCE/；大原数据保留外置盘R042目录。
R040c于13:52:44Z exit3，首档连接异常；tracked实现diff为0，没有Ohio1×/p99达标交付；五份未验证实验草稿和错误证据交一级，不冒充完成。详见REPORT-R040C-CLOSEOUT.md。
R042退出后未及时验收跟进；此后每次派发同时挂独立PID守护，不能只靠执行器自报；退出通知后15min内验收并notify。
已落地ops/t2/liq/bin/pid-guard.sh；sh -n通过；两已退出PID98560/4122的实际通知命令均exit0，证据pid-guardian-verification.json。
R041最终nonce256、当日upper$0.0429224228391423630、累计upper$0.0627742242384663010；未决0。此前UNKNOWN原journal保留，不重试不释放nonce。
本线不再跑真钱、不开新探针，不自启执行器；等一级新指令。既有草稿、日志、缓存不删除。
