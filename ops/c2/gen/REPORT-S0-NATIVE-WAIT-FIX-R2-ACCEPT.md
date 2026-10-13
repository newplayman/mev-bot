[DONE] S0 native等待两轮有界接受并按既有一级预授权恢复；报价恢复仍UNKNOWN。

首medium77558反例证明过deadline仍native commit/取消原ITIMER，拒收未合。第二high25337已退出；二级专题11test/10.368s全过、真实.2s deadline延迟到.301s时不commit，原ITIMER4.999998→4.999837保留。作者139回归原输出与二级68个quote/P0集成0failure/0error保留；没有第三轮同spec。

独立三进程AST提取真实c158 observer与冻结R4 sender dispatcher，24 OBS+6 S0+3 S1在33.55195s完成，min间隔1.006880/max1.061165、无<1s，RSS27.09375MiB。首stdin multiprocessing driver失败原输出仍保留，不算成功；改持久competition_driver.py实际复跑成功。只证明有限竞争边界，非生产永久公平性保证。

合a29c32af，host_rpc_guard.py SHA3f60f558fd8dbd6287b2313bf0380c9cb2f106f3603930b5c5f41d7bc871ba0a。一级16:12Z S0管线预授权：20:43:08Z 3300845→3324719，保留backups/native-a29c32af-20261013T204308Z前源/HB/offset，start_pipeline.sh exit0，offset133383不退；observer3209830/continuous908277未动。S1冻结stage仍529614…，不替换S1/observerguard。

20:48:23预飞共享锁竞争导致candidate GateTimeout停本轮line353/offset136092；21:01只读核3324719仍活，20:58:47已自动下一轮line354/offset136479，不做盲目重启。最新快照deploy/readonly-20261013T2115Z.stdout内容实际UTC21:03:11显示candidate21:01:05 drpc429停本轮98/120；thread快照内容实际UTC21:04:47仅主线程，watch worker已退出，新scope已派medium81129诊断/修复；watchlist仍19:40旧408/coverage0，不能宣真实quote恢复。继续G1全量HF记录/运行证据，不扩大资金路径。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-native-wait-fix-20261013/r2/parent-review：shared-tests.stdout、counterexamples.json、competition-file.stdout、integrated-68.stdout、deploy/{apply.stdout,after-read.stdout,readonly-20261013T2115Z.stdout}。所有testfixture持久外置，不删文件、不签发/key2/付费端点。
