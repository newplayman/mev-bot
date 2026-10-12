[DONE] C021 Mac监督器状态修复、代码小修、实际跨轮验收完成。
bridge-state.json已mv为bridge-state.json.stale-0647Z；新状态初始仅offset=398/remote_size_seen=398。
mirror无旧terminal_failure，保持offset=0及原状态；Ohio镜像inode2895564、cursor0、lag0延续。
旧supervisor状态均mv归档，包括stale-bridge-20261012T071121Z及pre-C021-code-20261012T071802Z。
代码：正常exit0+NORMAL_DEADLINE覆盖last_status并清旧terminal_failure/last_error；本轮UNKNOWN仍停，不改资金watcher闸门。
测试：python3 -m pytest -q test_supervisor.py test_ssh_wiring.py → 12 passed in 7.38s；含旧失败正常续期及本轮UNKNOWN停机。
新supervisor67099/guard67100持锁；mirror67169→67655、bridge67170→67881均首轮exit0/NORMAL_DEADLINE后续轮RUNNING。
Ohio116901存活、stopped=false、attempts=[]、PROBE_STOP不存在；最新07:02:41Z事件与Mac回传一致。
证据：ops/t2/liq/T001/C021-ROOT-RENEWAL.json（状态/PID/三文件SHA）；本任务未连feed、未发交易、未改Ohio文件。
