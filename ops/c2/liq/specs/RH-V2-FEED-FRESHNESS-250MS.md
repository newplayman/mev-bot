你是三级直接代码执行器，codex gpt-6-luna high资金路径例外；不再委派，不改其他WT/TASKS/AGENTS。按一级2026-10-13T22:51Z（INBOX末节）落实新独立feed新鲜度任务，不做L1对手/全栈/测距。
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory 或 TempDir Drop 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff。临时目录用 tempfile.mkdtemp() 或 Rust keep()/into_path() 只建不删；命中自动清理时交执行器机械替换后复跑，实质内容按原证据保留。
新WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-v2-feed-freshness-20261014，branch liq/rh-v2-feed-freshness-20261014，base81e82056。独立整包WT wt-liq-rh-v2-final-cash-bundle-20261014在跑，禁止编辑它；只交固定commit后由二级并包。
目标：LIVE前每条feed消息lag=recv_wall−该块时间，或有证据边界的块号时间拟合；lag>250ms不产候选、不发，记“无法观察”区间，断流不算无机会。health_tick新增lag行（RH录制+实盘机），并准备实盘机CPU/iowait/读循环1s采样。
现状：rh_hotpath/src/feed.rs的FeedPayload只取l2Msg未取header时间；scripts/liq_wsnet/r046_runtime.py实际owner封帧→UDS，rh_engine official reader/owner canonical/paired路径已有。必须读真实接口并接入；不只写helper/标签、不新连feed。
1. 原feed header block时间来源必须字段证据明确；秒级时间不伪装ns精度，负lag/时钟漂移/时间缺失/未认证拟合或误差无法保证≤250ms→UNKNOWN/无法观察。保留recv_wall/monotonic同机器对应及时间/区块hash来源，不把timestamp下界估计当精确时间。
2. 真实owner ingress每消息/tx、完整frame更新新鲜度；候选生成入口和OrderPath签发前均闸住，不能仅health显示。队列里旧候选即使此前fresh，发送前必须重新看当前证据。累计gap/backlog恢复不能把旧feed算fresh。
3. “无法观察”区间起止及reason持久记录、候选不生成与send无调用可测；missing lag默认阻断LIVE。LIVE默认OFF，已有STOP/预算/owner/typed guard不放宽。
4. health_tick加数值lag/来源/precision/clock证据/observe状态与阻断计数；RH录制路径和实盘engine复用实际采集字段。系统指标工具读取/proc/stat CPU/iowait与已有feed read-loop耗时，1s采样JSONL；只写码/离线fixtures，不安装服务、不启动实盘机collector。无法获得真实读循环耗时须null，不能测CPU代替。
5. AMD mock/原日志至少覆盖250ms边界、251ms候选0/send0、时间缺失/负lag/clock失配、断流无法观察、积压恢复旧候选仍拒、fresh可信输入可到原有非经济闸。实际runner公共入口反例，禁private-only测试充数。真实录制golden只用已有AMD缓存，缺时间正确UNKNOWN；不新RPC/WS。
硬线：不签名/send/部署/开LIVE/删STOP/秘密钱包读取/生产锁/服务启停/节点~/rh/家用路由。禁止任何删除含fixtures cleanup。Mac不cargo，单进程≤300MB；AMD ssh d3-111-claude独立研究stage，nice10/prlimit4GiB/jobs1，实际总RSS≤8GiB；target用外置已有可复用目录，不改他人源。测试前后source/config SHA manifest同，原stdout/exit/pid/有界≤20min守护。
18min短单截止由二级启动时给；长编译后台交实际PID/守护，不模型陪跑。REPORT-RH-V2-FEED-FRESHNESS-250MS.md≤20行，首标签、commit/clean、真正接线file:line、原tests/manifest/SHA/UNKNOWN、无生产动作。不得称实际部署健康或LIVE放行。
