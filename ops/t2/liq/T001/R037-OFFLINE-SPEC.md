# R037 离线返修：reader退出、宽触发、自限频、事后归因
用户一级R037：先补R036（父已完成对账12行），派luna medium40min；只离线开发，交diff一级审，审过仍须用户再次确认才能运行。
执行树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r037-router-trigger；branch liq/r037-router-trigger，base fab10c35，runner原SHA5addbc717265df08e67d04a103e162cb3c4c03f0991e794d26ffdd7e8c52fe08。
单一 gpt-6-luna medium writer，40min总预算含测试/修复/报告，不再spawn/转委派/独立复审。不合父线，不SSH、不HTTP/RPC/真实feed、不读或加载真实key/API凭据，不签名/广播；本轮没有真钱授权。
允许scope：scripts/liq_wsnet/r028_feed_provider.py、r028_trigger_runner.py、r028_funds_path.py；必要的小修tools/feed_recorder.py（改动SHA需交审），新增tools/r037_*离线脚本/针对性tests和R037证据报告；不提交INBOX/一级旧review/别线文件。
1 reader：stop后阻塞recv在<=2s退出（socket shutdown/有界recv等）；正常退出、join再释放flock，活reader不释放锁。使用真实socketpair或阻塞fake测试close<=2s，含读线程仍活/错误/finally路径，不仅FakeReader.is_alive假装通过。不改变生产服务。
2 trigger：取消“calldata字面含池”要求。仅to在R029/G018触及排名前5竞争池的已证路由集合，且selector是这些路由真实成功swap样本中观察过的selector；集合、去重、样本、原raw与日志hash join、源SHA写入证据。multicall等包装swap只能作为历史观察proxy，不把未知selector宣称ABI已证。
触发必须明确router_selector_proxy，实际池集合此时未知，仅candidate pools；不得把G018排名pool当作每笔实际触及pool。更新provider+validate_trigger+main证据准入+fixture完整接线，旧evidence schema兼容。证据篡改/wrongto/wrongselector/缺SHA拒绝，禁止只是删除一行但main仍拒新格式。
独立reader持续arrival戳/有界queue、50ms与seq差>=2闸门、ARMED+耐久nonce/reserve、UNKNOWN真发送停、不重试、不释放nonce、热路径零RPC零签名零fsync、TTL<=60与BR>=6s全部保留。
3 cadence：两次实际SEND_START间隔>=30s，单run最多20，run_timeout<=1800。限频等待在等待/武装前，禁止触发后sleep/RPC/签名；节流时reader持续工作、旧到达丢弃，不睡30s后发送陈旧cache事件。journal记录跳过原因/实际间隔，测试连续高频、刚好30s/小于30s/无触发/错误/退出。
4 replay：R029原始frame，真实窗口约1800s，报告raw eligible events/min与应用50ms/武装/30s限频后的模拟发送数和窗口/计时假设。目标原eligible rate>=2/min，达不到如实BLOCKED。分母用采集mono时间/已证metrics，不能用本次解码walltime，不拿重复帧/重复tx抬速率。保存机器统计JSON、可复跑command、stdout、脚本与输入SHA。
5 posthoc：新增离线归因工具，吃captured receipt/logs+canonical blocks/tx信息，不进热路径。对每trigger确认receipt成功且实际Swap日志触及池（可能多个或没有）；每实际池找trigger之后首个碰同池的其他地址，排除触发sender和探针EOA，位置按canonical receipt/block验证，输出我方及竞争者相对trigger的Δ块/idx、明确trigger角色/未知。窗口有界且写明，没日志/没有canonical证明写UNKNOWN/NO_SWAP/NO_COMPETITOR_IN_WINDOW，不能填0或证明无竞争；它是同池时序代理，不是因果backrun。
离线工具测试用fake captured响应和既有G018实际raw/log关联，拒绝wrongpool/removed/reorg/同sender、区分无实际Swap、other address/多池。不得本轮去RPC采集新证据。
输入：父根ops/t2/liq/INBOX.md R037；父根ops/t2/liq/T001/R036-CLOSEOUT/（journal0发送，stderr reader退出卡住，live-exit124，read-only余额/nonce对账）；父根T001/R035-FINAL-REVIEW/G018证据。
R029 raw /Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2/feed_raw/feed_20261009_21.raw.gz SHA9a6751c35daf52c064e9cdb5a28110751ccf5403261304108a3f1c939325a343；summary位于该phase2目录，decoder tools/r029_offline_decoder.py。
G018 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g018/run/{candidate_pairs.jsonl,validated_swap_logs.jsonl,feed_tx_index.jsonl,analysis_result.json}；candidate SHA333d2b42d7c70af564669b006d58f445fa4d996527a1bb858c54f179ef745688，logs SHA8d991427e62ec89e1fe63b843d897b3b60f52f9c0d1bd63482a5031dd33b92b8。排名/路由自行从源重算，不只top1/top2两样本。
交付：English code commits；REPORT-R037.md<=25行（中文，首[DONE]仅离线完成或[BLOCKED]）；完整净scope diff、各源代码/配置/证据/回放脚本SHA、完整定向测试stdout及清单、干净工作树HEAD、无密钥且禁用的max20/<=1800模板，实际UTC起止/总预算。不要全仓扩测或为了PASS删除旧安全测试。
资金钥匙仅保留路径引用 /home/ubuntu/rh/secrets/probe_key；唯一probe0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，零值self，不加其他钱包/转账/合约，不设置RH_LIVE_ARMED或LIVE_STOP。所有临时输出在外置盘。
反造假三条：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何“一致 / 印证 / 接近 / 优于 / 充裕 / 稳健”必须紧跟数值与差值；做不出换算就写“无法折算，原因是 X”。
3. **判据退化要自己发现并报告。** 分母接近0、某档n过小时显式标DEGENERATE并排除出总判，不得混入总裁决。
