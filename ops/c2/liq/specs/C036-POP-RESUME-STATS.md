unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C036-POP 单3：暂停续跑+真实23笔人口对账，<=20min
agy gemini-3.8-flash-medium(新调度/汇总任务首次medium)，本单至13:10Z，总14:00Z；允许独立后台长计算，禁止你陪跑/Task子代理。
WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c036-pop-script-20261013，代码6f46d485/source6b9c4a1b2bd11981af187c8be43d383b88856744e10382ef96cbde2a645d3ec5不要改分类器。交付 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036-pop-resume-20261013。
AMD stage ~/mev-research/liq/c036-pop-20261013，RPC仅127.0.0.1:8547；一级07:55Z准nice10/4GiB/self oom1000/独立后台，总14Z。只研究不funds/secret/节点生产/~/rh/feed/服务；不unfiltered ps/不输出args/env/密钥。
二级只读发现之前population2705708已退出exit0，progress为PAUSED_STALE_HEAD，不是完成：938056独立hash队列，首批限3000只核700(96闭环/27未知金额/244库存拒/34原生拒/299零剩余)，尚2300批内+更大量队列未处理；RSS60.8MB。不能把unprocessed2300当全人口剩余，真实全队列尚937356。
1. 先正确fresh gate eth_syncingfalse/head<=10s；无残留你自有旧PID才续。复用已有SQLite/receipt索引/逐hashtrace，禁止重扫历史getLogs。旧程序每次会重读候选/receipt，可用已有DB直接run_verification_pipeline(caches参数None保留已关联队列)并设--limit<=3000，避免重复扫3.45GB；基于现有接口写小运行包装，不改classify。RPC用透明wrapper强制串行<=1call/s，避免再次挤慢live头；保持每批fresh gate/finite timeout/响应16MB，上次UNKNOWN不自动无限重复trace。nice10/ulimit-v4GiB/selfOOM1000。硬截至14Z保护自有新PID，进度/JSONL追加/退出码保存，长计算后台nohup/setsid后<=30s确认并退出本单。
2. 真基准先汇总：benchmark43已完成26positive/16库存拒/1native拒，SQLite queue含block原人口。join q.block_number/evidence逐hash，分核心86729116–86745520与宽86709912–86751793，给原23人口闭环表/金额；若原23中某些过滤边界不同，列实际16/23/26/43的来源差异，不硬凑。不能只把26wide称已复现23；要把原candidate池IDs/块及闭环证据逐笔放benchmark-core.tsv/json。
3. 按窗口匹配已核唯一hash汇总部分金额分层频率区间(经济闭环窗下界/未知窗上界，区别候选活动定义)，未知金额/未处理/原标签尚未trace独立列；同hash多pair利润只计一次，所有SQL/命令/退出与source SHA可复核。实际经济爆发定义>=500/持续>=5min缺时间证据则经济窗UNKNOWN，别把任意单tx正利润就称burst；年化/q不出，engine可达及对手落地块从已接受C017报告引用否则UNKNOWN。
4. 写REPORT-C036-POP-RESUME.md<=30行，真实续跑PID/初RSS/oom1000/nice/硬deadline/日志/DB路径，基准population实数与分层partial表；报告要标尚在跑/未处理，不能把代码exit0当全完成。把精确PID返回c2，c2挂远端退出/14Z守护。若freshness仍不合格，保存原样+raw2RPC闸证据后停，不能重启节点/扩大RPC并发。
20min完成小包装/真实汇总/续跑启动就退出；不删除/reset/forcepush，不新装工具，Mac不处理大cache，临时只外置盘并永久保存。包装若需commit仅自己文件，英文commit，不stage已存在未tracked报告。
