[DONE] R044 Ohio部署与冒烟启动完成；尚在bootstrap，未判PASS，真实研究指标PENDING。
A源码9c89292f/元数据c6b90d10/报告e56fd4ee；tracked clean，仅原两份spec未跟踪；B冻d0709635最小分析包。
新aarch64-musl静态tri3二进制8254216 bytes，build-std offline exit0，无下载/安装Rust目标；旧bin完整保留。
binary SHA256=d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3，Mac与Ohio独立复核一致。
原pack34项size/SHA：本地与Ohio均0差异；pack哈希c111a0f66b263dafa2c147f6e5443c9738c529731d35826284bba22bce0977a3。
部署/home/ubuntu/ohio_research/r044-shadow/run-20261010T164422Z，Ohio根盘68%，只新研究目录、不改~/rh或系统服务。
Ohio系统Python缺websockets，隔离vendor复制现有15.0.1纯Python源码，排除Mac.so，不修改系统环境/下载依赖。
CLI预检发现两个--flag=true被实际binary拒绝；根只改部署runtime副本为--allow-remote-rpc与--skip-hooked-signals。
原pack未修改；override patch和runtime工具SHA见T001/R044-RUNTIME-CLI-OVERRIDE.patch与启动evidence。
修后CLI通过参数解析，故意缺输入exit1、RPC0；禁止影子以外子命令，没有钱包/私钥/签名/发送路径。
第三方官方RH HTTP→统一只读gate18600→本地WS bridge18601，真实chainId4663；不使用真实feed。
16:47:26Z根有界控制器46486/独立guard46487启动；Ohio engine504048真实存活、初始head85149278，正在eager bootstrap。
首检bridge state_updates11、poll_errors0、WS订阅0/push0：属于bootstrap未订阅，不冒充已收到真实池日志或实测PASS。
输入1080池/tax1443条，tax约69.54h，历史/UNKNOWN fail-closed；hooked152排除；决策0可接受但无实际状态更新不能PASS。
每10s采CPU/RSS/decision ms；持续3次>80%停止自己engine并最多缩表两次，每次独立level目录与960s engine watchdog。
smoke整体有界3000s容纳最多3次尝试；单次engine外层960s，目标900s、实测≥850s；429/quota锁存不重试或换端点。
root还核真实total_logs_captured>0，避免bridge仅更新header被误当引擎状态更新；其他PASS判据沿A验收脚本。
仅smoke实测PASS才先notify一级，再正式7200s/外层7260；绑定实际PASS watchlist SHA，2h退出通知根做N..N+3采集/归因。
根控制器/状态/日志在codex-t2/r044-shadow，自动完成/异常notify；不使用模型轮询，不开新B执行器。
证据T001/R044-OHIO-SMOKE-START-EVIDENCE.json、R044A-ACCEPTED-READY.json、R044-ROOT-SMOKE-CONTROLLER.py；TASKS/状态板已追加。
