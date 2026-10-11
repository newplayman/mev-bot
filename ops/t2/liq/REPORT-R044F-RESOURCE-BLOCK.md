[BLOCKED] R044F 离线准备因执行器额度耗尽停止；在线影子未启动。
flash-medium PID74194启动约3.19s后exit3，HTTP429 model_cooldown/RESOURCE_EXHAUSTED：Individual quota reached。
无新commit、代码或构建产物；工作树仅未跟踪的根派发spec，原始executor.log保留在外置任务目录。
此为资源阻塞，不计实现失败，不升级、不换执行器、不循环重试；服务reset提示冲突，不推定自动恢复时间。
证据 T001/R044F-RESOURCE-BLOCK.json、codex-t2/r044-shadow/R044F-offline-flash-medium/exit.json 与 executor.log。
F预案保留；Mac同源构建/离线重放未验证，家庭节点/2h运行均未启动。待额度恢复或一级调整执行安排。
E原预算小返修PID73868/守护73869继续，截止02:07:39Z，0RPC。
已更正TASKS/状态板并notify一级。
