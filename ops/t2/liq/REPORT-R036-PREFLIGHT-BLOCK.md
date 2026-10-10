[BLOCKED] R035已合入/部署/只读预飞PASS；审过版本硬上限900s与R036的5400s冲突，待一级审两行补丁。
本线合入bc15cf4f，代码逐文件与审过dc304739完全一致；Ohio全部署SHA核对PASS，保留他线staged文件。
运行目录 /home/ubuntu/ohio_research/r035-trigger/run-20261010T044056Z；只部署审过原版，未部署补丁，未签名/广播。
审过runner SHA256 a8645399e9f852e6c4a10c95ef1d8e75a98ce92658ebb2cc7a8f367519d4c690。
运行副本配置 SHA256 caf3551fd1a59bc83a336a44b9965b4f8881b60f16c03df862817fcb12278f2f；max20/run5400，唯一探针/key仅路径。
04:42:43Z PREFLIGHT_PASS（exit0），chain4663，latest=pending=224，key_opened=false；BR只读HTTP400_EXPECTED。
预算完整汇总两份历史journal：当日upper$0.0058315348815030010，累计upper$0.0256833362808269390，无未决nonce。
20笔hard gas reserve upper$0.19739451600，加历史仍低于日$1/累计$3；合并carry源SHA与两原源SHA已保存。
准备时无其他feed进程/连接，统一flock可取；真正运行前仍须重新核验独占。
阻断证据：dc304739 scripts/liq_wsnet/r028_trigger_runner.py:486-487 仍检查0<run_timeout<=900并报(0,900]。
最小补丁仅把此检查与错误文本中的900改为5400；不变更max20、TTL60、gas/预算/钱包/UNKNOWN条件；已compile PASS。
待审文件 T001/R036-TIMEOUT-REVIEW/R036-TIMEOUT.diff，diff SHA256 9d9fc9824b64255d2139c0581fc77226b7772aaa89dfcaa31006fa30a9365e6f。
补丁后runner SHA256 5addbc717265df08e67d04a103e162cb3c4c03f0991e794d26ffdd7e8c52fe08。
请求一级确认该补丁SHA；原因来自用户“只能运行一级审过的runner版本”授权条件，不能把5400配置视为新代码SHA已审。
一级审过后应用该两行、Ohio核新SHA、重新预飞及独占feed，再按外层5460执行；UNKNOWN立即停、不重试、不释放nonce、对账≤25行报告。
证据与manifest均在T001/R036-TIMEOUT-REVIEW/；此次未启动live，不能记20次完成。
