[ESCALATE] T126：04:20提速工程已实际派发；现有原始采集继续运行。

- 现路径已先全窗Swap getLogs，再候选块receipt；并非逐块取85.7万块全receipt。04:18实账453逻辑RPC/485942853B，已扫208000块/503247 Swap日志。
- 新high38145至04:31:52：自适应20000块getLogs、按tx事件方向/币流先判闭环、仅闭环候选取单txreceipt与缓存header/token元数据，避免完整块收据放大。
- 一级04:20已准家庭≤20rps/总帽按需上调，lag>50块降速。新实现必须记录lag参照；eth_syncing=false不能冒lag=0，缺可靠参照保守降速。仍无官方feed/第三方。
- 旧数据窗口与预算携带不reset；新代码验收后root按已知PID/startticks停旧作业、保留partial再续跑。提速版本尚未运行，不冒充已切换。
- 原分析high35731 SSL UNEXPECTED_EOF/grpc2，OUT不存在/0文件，拒作完成；同档high38851唯一新目录重派至04:38:56，0RPC/SSH，先交可执行离线日报。
- 25843与26476旧CHECK已分别在T125/T124收口，此次去重不重派。
- 当前4个agy(27350/31420/38145/38851)及1个ROOT真实数据作业，模型不超4；0新feed/真钱。05:40绝对截止保留，UNKNOWN不补0。
- 原始最新采集日志与安全PID快照：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-rh-census-capture-20261015T041426Z/t126-progress.json。
