[DONE] R044 A/B已并行派发并挂独立PID守护；当前为准备阶段，尚未开始15min冒烟或2h采集。
两项均agy gemini-3.8-flash-medium，阶梯v2首档第1次，失败0；准备截止16:04:35Z。
A PID 11375 / 守护 11376；独立分支liq/r044-shadow-a，base da242df2。
A核选ff85a942/72122957/da242df2中shadow+tri3+hook实际接入版本，交叉编译和冻结SHA；hook未集成则排除hooked V4并披露。
A准备既有watchlist/tax/persistence及freshness、只读RPC统一gate、安全pack和RUN_PLAN；900s/960外层冒烟，7200s/7260外层正式，根审后自己启动。
B PID 11455 / 守护 11456；独立分支liq/r044-analysis-b，base a6253a63。
B准备每条两腿/三腿decision的N..N+3真实环路/净现金流对照、同universe反向普查漏报、N+1可达净利区间；暂无最终数据，不伪造指标。
第三方免费RPC总≤10rps，设计滚动1s≤9留余量；初始化、batch元素、采集、复核与事后计同预算。429/额度错误锁存停并notify，不切端点绕限额。
仅rh-engine shadow；不签名、不发送、不加载钱包私钥、不动live目录。新研究目录/home/ubuntu/ohio_research/r044-shadow/<run>/。
本轮默认不连可选feed；实际feed到达时刻写UNKNOWN，第三方状态到达时间单列。
命中/误报/漏报分母与覆盖明示；无人执行不直接算误报，同池不等于同环路，未知费用不当0；大文件留外置盘。
长跑由根启动，三级仅准备pack/短fake验证，退出由独立PID守护自动notify；收到后15min内验收并notify一级。
15min冒烟PASS后、2h开跑前先notify一级；本次新任务为影子模式，不恢复真钱探针。
证据 T001/R044A-SPEC.md、R044B-SPEC.md、R044-DISPATCH-EVIDENCE.json；守护脚本bin/pid-guard.sh。
