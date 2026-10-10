[DONE] R036只读对账闭合；零样本，未完成20次测量，reader退出故障转R037离线修复。
06:26:58–07:57:58Z，5460.055s；exit124，外层timeout终止；审过runner SHA 5addbc717265df08e67d04a103e162cb3c4c03f0991e794d26ffdd7e8c52fe08。
配置SHA 9d3c38c9be23a931d2034a4fd303365069eb34f3312ceea183fccd38e7d77eaa；06:26:29Z预飞PASS、启动前独占feed。
父实际复核journal：RUN_START1/SIGNED90/ARMED90/NOT_SENT_DISCARDED90（最后no_trigger）；TRIGGER/SEND_START/ACK/SETTLED/UNKNOWN均0。
0触发/0广播/0回执/本轮gas $0；nonce latest=pending=224，前后不变，余额下降0wei；未决nonce0，feed锁已可取。
当日upper$0.0058315348815030010，累计upper$0.0256833362808269390；未重试、未释放未决nonce、未改生产服务。
results为空，Δ块/块内位置/竞争者/分段p50/p90/fsync测量均N/A(n=0)，不能声称热路径验证通过；stale0。
退出证据：live.stderr在provider.close报feed reader did not stop; feed lock retained；未退出reader被外层timeout最终杀死。
自动报告未生成的直接原因：completion-controller等live-exit的SSH被remote host关闭，exit255，check_returncode中断后未执行对账/归档。
原监督器保存了live-exit，但控制器没有只读SSH重连/续收尾机制；本轮由父补齐，未重启真钱进程。
证据 T001/R036-CLOSEOUT/（journal/exit/stderr/账户/对账/SSH失败及SHA manifest）；journal SHA ac47c3266047fbeb005a8002b6cb5fb7ef8e5cdeabdca6e3b8caaea3d9cf31dc。
R037只做离线：reader退出、路由selector宽触发回放≥2/min、发送间隔≥30s、事后真实日志归因；一级审后还须用户再次确认才运行。
