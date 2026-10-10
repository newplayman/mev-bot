[DONE] R044 16:13Z返修派发完成；仅派发完成，影子运行尚未启动。
一级新预算与INBOX已核，A/B各2400s，绝对截止约16:54:53Z；wrapper到期终止仅本executor进程组。
A：gpt-6-luna medium，v2第3档第1次；worker PID37333，独立guard PID37334。
A隔离分支liq/r044-shadow-a-luna，base fc6779f7，CWD wt-liq-r044-shadow-a-luna。
A重点：第三方RH4663 WSS+HTTP只读统一gate；无WSS就在gate中轮询桥接；总滚动≤9rps、429/quota锁存停。
A必验：elapsed≥850s、engine exit0、blocks>0、真实状态更新、blocked_methods=0、summary存在；1s/exit1/blocks0必须FAIL。
A修CPU/summary竞态，2h绑定实际PASS watchlist；目标仍900s，外层960；正式7200s，外层7260。
B：gpt-6-luna high，v2末档第1次；worker PID37332，独立guard PID37335；再失败交一级。
B隔离分支liq/r044-analysis-b-high，base f37e2f0，CWD wt-liq-r044-analysis-b-high。
B最小可用：真实方向、执行地址tx内Transfer/native/flashloan净变化−gas、同块有据价格折USD、manifest税和时效、N→N+1模型。
B缺native/价/费用/字段/位置证据标UNKNOWN，不为完整拖延；UNKNOWN可以明确交付，不能伪造利润或未来因果。
实际ps确认两个codex及两个独立sh守护存活；CLI日志header分别确认model gpt-6-luna与reasoning medium/high。
有效失败计数A=1（flash-high），B=2（flash-high+medium返修后）；早先medium plan-only仍spec问题不计。
日志/退出证据：外置codex-t2/r044-shadow/{A,B}-revision-1613-*；根spec/dispatch SHA见T001对应文件。
执行器只离线/fake准备，禁止真钱、私钥、真实feed、新网络采集和自起长跑；根收到交付即验收。
冒烟PASS后先notify一级再启动2h；本轮派完结束，由独立守护唤醒，不开模型轮询。
