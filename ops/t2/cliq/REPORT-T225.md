[ESCALATE] T225 LC-B PID42385退出已只读核实
- 该PID是10/14 19:09Z按一级一次恢复授权启动的资产列表scheduler，非新代码执行器。known PID现无，scheduler.pid为0B。
- events末行17:12:12.777499Z scheduler_stop，末次fetch_attempt17:12:07；state末成功fetch17:02:06.529936Z。
- 对应scheduler-20261015-restart.log为URLError/SSL UNEXPECTED_EOF_WHILE_READING退出。TLS EOF底因UNKNOWN；没有将其归为pkill/执行器清理的证据。
- 只读资产轮询，无资金/nonce影响；未手动HTTP GET/未重seed/未改包/未删pid或文件。旧一次恢复已用，不自动再起生产scheduler；请求一级裁是否同冻结v4原流程再恢复一次。
- 证ROOT-T225-LCB-SCHEDULER-EXIT-20261015.json（含尾行与hash）。R4 300s pilot同时持续，节点健康、UNKNOWN0/wouldsend0。
