[NEED-APPROVAL] AVAX累计RPC上限40000→55000（追加最多15000记账RPC），未执行
验收：2026-10-13T11:58:29Z；agy68966退出，原REPORT/plan/launcher/source摘录存在，未启动采集。
- nc_launch源码18–30行读保留ledger40000并设置NC_REQUEST_LEDGER，111–123行给子进程传同账本/55000累计上限。不是新进程重置预算。
- failure函数536–601行：每缺块header+尝试bulk receipts，无actor也会取整块；正常批量路径3685×2=7370成功调用，fallback含bulk尝试+逐tx收据+重试，额外数量UNKNOWN。
- boundary/价格/元数据额外请求数量UNKNOWN，15k不能保证收口；仍守硬上限，不扩大/拆新进程绕过。
- launcher/source实际hash核对：nc_launch b08f84c67baa11dfbba017f3970648273d3b1fd54767648c004df506a0895a1a；census4ff51ef6dcfec5013c008986f73bac77951ba11b68d77ea849b030d394fcf890。
- 脚本ledger=40000/hash/缓存/manifest=PARTIAL_BUDGET_STOP预飞，nice10/ulimit3GiB/每端点1rps/外部workers2及内部stage3workers1/byte3GiB保留；新一轮时间上限从启动重设14h。
- 只待一级批准+15000累计记账RPC；不付费、不变生产/节点/服务；proposed_resume.sh只bash-n，没有实际运行。
