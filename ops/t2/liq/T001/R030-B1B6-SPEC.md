unattended, do not ask Proceed
你是 t2-liq 的三级执行器。所有报告简体中文，代码标识/commit英文。独立工作树仅改本任务文件，不改本线或别人分支。不删除任何文件，不 rm/reset/force push；不改systemd/cron/账号/路由/iptables，不停生产服务，不启停nitro/live引擎，不碰18.191.158.48或家路由器。临时/输出只外置盘；Ohio仅用户授权的只读探针/测试目录，不碰其他~/rh内容。凭据仅经获准路径由程序加载，绝不输出env/token/key，不复制私钥。不得签名或发送真钱。遇安全阻塞写[NEED-APPROVAL]，其余继续。用户当前本会话授权R018/R017/R028派发，最新规则覆盖旧feed禁连：全机器同时最多1条feed连接，现场检查已有连接/进程，统一Ohio /home/ubuntu/ohio_research/liq-feed.lock锁，无法排除已有连接即不新连；4xx立即停止+notify，断线≥60s再连，最多3次，禁止无限恢复。Ohio磁盘90%：只允许本任务有界小输出，gzip总≤500MB，不能删除清理。
反造假三条禁令（原文）：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
冻结交付commit+clean状态、每个改动文件SHA、具体测试命令和原stdout、原始数据路径/哈希，报告≤20行。未完成现场验收不得宣称PASS。进度与完成都经本地 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify 中文告警（≤400字）。阶段成果可以notify根后结束，不靠模型轮询持续监督。长周期监控仅交脚本与启动命令，须由根安全抽查后启动，不能伪称监控在跑。

TASK R030，用户一级21:15Z明确 luna medium 返修40min，交diff。本树CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r030-b1b6-repair，branch liq/r030-b1b6-repair，基线8b5f86c664db4232816385aadf2870449b400b1c。新的独立三级开发任务，不沿旧模型常驻。
核心只改 scripts/liq_wsnet/r028_trigger_runner.py、r028_funds_path.py（必要）、新tests/test_r028_trigger_runner.py及本任务R030文档。R011C已审代码保持，必要R018接入以当前根9c559088 tools/feed_recorder.py SHA38d55217bc4e8f95085f846b8e2933011d82b0aef83b2f03b0fc399abdee5c27为准，本树旧feed未修，不直接用；可git show取该已审源到独立新路径，但不要修改根/另一个phase2工作树。
阶段2由agy liq/r029-phase2执行，可能已占唯一feed；你本任务全offline fake，无任何feed socket、真实HTTP/SSH、私钥加载/签名/广播。实现live路径可以引用probe_key但不运行。新runner保持默认off、唯一EOA/唯一key_file/仅零值自转账、预飞PASS与一级新SHA接受门；完成只交diff，不能真钱跑。
以下一级审查是本轮验收唯一主规格，逐条B1–B6实现并加真实反例（旧实现会失败），不是仅mock私有小函数。必须至少一个完整run fake成功和一个发送异常后恢复canonical记费并停机的全链路反例。提前创建线程池，send prepare合并避免双限速；socket真实warm检查与freshquote签名前检查保留。
根额外已实跑两反例：旧_observe_after我方零值自转账seq11无法进入pool Swap筛，actual our_seq=None；缺完整带日期历史ledger时run已达到FakeAdapter.load_signer。修B5改canonical (block,index)三者位置，feedseq仅附属；修B6对未知/缺历史账本在任何signer加载前failclosed，不能只在报告写BLOCKED但代码能绕过。独立journal不得继承R011C route sample≤20；原R011C已发生费用不能凭空忽略，作为有来源SHA/日期/真实账本的carry-in，并禁止重复计费。可离线读根 ops/t2/liq/T001/r011c-run1/ 已公开journal/receipt用于准备迁移（不SSH钱包、不读取secrets），不可凭R027文字$0.018当作完整账本。
B6自然日先按UTC并在报告明确该定义供一级审（未审之前不实跑）；日gasUSD≤1、截至2026-10-16累计≤3，并硬截止，UNKNOWN pendingreserve不释放，初批run≤20、日触发≤100。预签但未广播NOT_SENT_DISCARDED不锁nonce，不能丢掉真实UNKNOWN；不得删除journal或文件，仅保留审计。
B1允许同进程feed读+calldata识别+send或阻塞pipe/UDS，禁止50ms文件轮询；recv/send同进程monotonic_ns，跨进程不能假定相同clock。B2触发只calldata_verified，从真实路由器/池+selector证明，receiptlog不能进入热路径，非目标跳过；池选择沿根R028-POOL-SELECTION证据并明确routerselector可信清单。
资源/停止：40min从实际开工起硬预算，所有fake测试/fixtures/temp外置盘。遇规格真实未知写UNKNOWN/具体BLOCKED并交已完成diff，不消耗真实预算，不继续等待阶段2。交一份REPORT-R030.md≤20行（逐B1–B6，commit与测试名）、完整core及测试diff（不裁剪），候选SHA、作者全套限定pytest原stdout和命令、clean。notify [READY] R030 diff待一级审（只代码候选），或[BLOCKED]有实际未决点，勿冒充真钱READY；新diff审后才能合入。

一级原审查全文：
# R028 trigger runner 一级审查（8b5f86c6，runner d390ca3c…）— NOT READY

整体：安全骨架可以接受（显式 live、runner SHA 校验、预飞 proof、只用探针 EOA、出现 UNKNOWN 即停）。但按现在的设计，**测不出我们想要的东西**，而且在 RH 上第一笔就可能停机。

## 阻断
- **B1 触发路径不在进程内（L88-113）**：靠轮询 JSONL 文件（每 50 ms、每次重新 open），光这一步就加 0–50 ms 延迟，远超竞争者的反应时间，测出来的“我方延迟”主要是轮询间隔。改为：feed 读取、触发识别、发送放在**同一进程**；或通过阻塞的 pipe/UDS 传事件，不允许文件轮询。recv→send 用同一进程的 monotonic_ns 计时。
- **B2 触发识别不能等回执（L78 receipt_log_verified）**：feed 里看到的已经是排好序的交易，触发必须在 recv 当下就从 calldata 判定（路由器/池地址 + swap 选择器）。只允许 `calldata_verified`；回执验证留作事后核对，不能放在触发路径上。
- **B3 gas 写死成 config.gas_limit=21000（L162）**：没有沿用 R011C 的 B1 做法（estimateGas + margin，上限是 hard cap）。L1 分量 >0 时交易会被拒，触发停机。每次签名前（或每 N 次）都要用 estimateGas+margin。
- **B4 无触发≠UNKNOWN（L386-390）**：已签名但未发出的交易，超时后不得标记 UNKNOWN 或保留 nonce。应记为 `NOT_SENT_DISCARDED`，丢弃 raw，继续等待，直到整个 run 截止。非目标池事件要跳过，不能抛异常（L391）。
- **B5 我方 Δseq 永远测不到（L342-359）**：我方的零值自转账不是 pool swap，进不了规范化流，所以 `our_seq` 恒为 None。位置改用 canonical 回执测量：触发交易、我方交易、首个同池 backrun 三者的 (block, tx_index)。feed seq 有就记，没有也不影响。
- **B6 journal 与预算**：R028 要用**独立的 journal 文件**。每条记录加 UTC 时间戳，按自然日汇总 SETTLED 花费，执行“日 ≤$1、到 10/16 累计 ≤$3”的上限。不要沿用 R011C 每路 ≤20 的样本上限：BR 已用 13，+20 必然被拒。R028 的上限另设为每 run ≤20 次触发、每天 ≤100 次触发。

## 次要
- 每次触发都新建 ThreadPoolExecutor（L284），改为预先建好；send 前的 prepare_send 调用了两次，可以合并。
- 竞争者定义“同池后续第一笔”只是近似，报告里保留这一标注即可。

## 下一步
luna medium 按 B1–B6 返修，限时 40 min，交 diff 给一级审。阶段 2 的 feed 测量照常进行；阶段 3 和阶段 2 不得同时占用 feed 连接。
