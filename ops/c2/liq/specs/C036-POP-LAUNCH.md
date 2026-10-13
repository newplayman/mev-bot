unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C036-POP 单2：真实小样本准入+独立后台启动，20min以内退出
agy gemini-3.8-flash-medium，新启动任务首次medium。截止11:30Z(20min)；后台总截止14:00Z。依据一级07:55Z明确允许amd自有RH节点人口后台计算，nice10/<=4GiB/self oom1000；不是资金授权。Do NOT use Task/subagent。本单明确允许独立后台长计算，但你不陪跑。
WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c036-pop-script-20261013；已交代码6f46d485，sourceSHA6b9c4a1b2bd11981af187c8be43d383b88856744e10382ef96cbde2a645d3ec5，二级复跑26PASS。只运行自有研究脚本及小包装，不改classify/资金/AGENTS/生产/他人分支。
交付 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036-pop-launch-20261013；远端stage ~/mev-research/liq/c036-pop-20261013(amd ssh d3-111-claude)。RPC仅127.0.0.1:8547，原cache ~/mev-research/liq/c036r2。Mac只编码/metadata<300MB。
1. 复制自有源码+SHA核同；正确RH8547 syncfalse/head<=10s；enforce self oom1000/RSS<4GiB/nice10。真实4已知hash最多8callTracer，直接真实receipt+trace→evaluate，不用合成fixtures证明；四hash见本WT specs/C036-POP-SCRIPT.md。核-80/-66.7/库存-2m拒，以及b274资产8101.149355/原生0/gas5437440534000wei。保留真实原JSON/退出码；失败fail-closed报告，不起全量。
2. 优先启动**基准小作业**：在AMD逐行筛candidate原缓存NVDAx3L/USDG事件宽窗86709912–86751793(核心86729116–86745520)，保留所有原候选/PoolIds，不硬凑23。小43行缓存可先不扫3.45GB收据，而逐笔本机RPC取receipt+trace。独立benchmark DB/jsonl/window关联，用同脚本/资源闸；由独立后台包装跑，完成写exit/progress，返回PID，不你陪跑。它的原始人口23闭环与否要可逐笔对账。
3. 主人口作业只起一个：原bursts/candidates/receipts真流式、SQL唯一hash+窗口映射；限本轮--limit 3000，避免get_pending_txs(fetchall)收满整个人口，known+UNKNOWN分层不虚称全核。原pipeline会导入全部receipt且续跑会再读cache，报告这一性能限制，不改分类器或做第三轮重构。本批完成后下一短单汇总/决定续批，未处理全部UNKNOWN。
4. 两个独立作业可并存但每个≤4GiB/合≤8GiB、并发RPC1每作业/合不超过2；装不了就按基准先/后主人口串行包装，不能开更多。外层ulimit -v 4194304、finite timeout到14Z、自有进程oom_score1000，不动nitro/strata/旧用户scanner，不服务/systemd/cron/secret/~/rh/18.191.158.48。新鲜度失败checkpoint并停，backoff有限，不堆重试。
5. 后台包装用nohup+setsid(只自有新进程)，保存PID、精确启动命令(无秘密)、初始ps pid/ppid/rss/etime/comm、/proc/<ownPID>/oom_score_adj读1000、log/progress/sqlite/jsonl路径、退出码文件、同源SHA。本单最多等30秒确认就退出；不要让agy等待14Z或整份3GB处理。
6. 阶段索引/receipts期间原程序deadline检查不足，包装必须硬截至14Z，仅保护自有新作业；timeout触发则写partial/UNKNOWN边界，不宣称自然完成。若自有wrap需信号只针对你新PID，不碰原用户/生产进程。碰权限失败写真实NEED-APPROVAL，不暗装依赖/不套sudo。
交REPORT-C036-POP-LAUNCH.md<=30行，真实4样准入、PID/资源/SSH退出码/源SHA/覆盖前沿及性能限制；一次性完成启动后退出。脚本未改不必新代码commit；包装如写只stage自己路径，英文commit。不删除/forcepush/reset，不fake数字。二级随后挂远端退出守护/14Z截止并做后续汇总单。
