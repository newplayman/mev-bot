unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级执行器agy gemini-3.8-flash-high，不是二级，不派下级。同一P0首medium91512质量失败一次，按协议升high第二轮；截止2026-10-13T17:15Z。原scope保留，不第三轮。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-p0-progress-20261013
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-p0-progress-20261013/r2
首spec WT外ART ops/c2/gen/SPEC-S0-P0-PROGRESS-CN.md，副本上层SPEC_CN.md；冻结生产production-before/及首报告manifest.json不改。二级真实反例上层parent-review/counterexamples.json、archive-counterexample.json及两个counterchecks.py必须先读。
仅local/mock/小修生产候选，不SSH/联网/部署/启停/签名/钱包/资金/私钥/key2/~/rh/18.191.158.48；RSS<300MiB，缓存、guard、fixtures全部DATA/外置。禁止删除文件目录（含rmtree/unlink/TemporaryDirectory cleanup）；不用Mac HOME缓存，不提交、不改ART/他人分支。
已核根因：alerts12736是loop_index；production source393提前提交整批offset130672（冻结338行恰EOF）再fallback四小时2400hourly/120每仓，最终mainnet.base.org HTTP525退出。旧未完成批处理UNKNOWN，禁止倒退offset/伪重放成功。新observer2684789、shadow908277不碰；仅二级验收后一级预授权start_pipeline重启。
必要返修：
1. 预算必须计每个真正HTTP尝试而非logical request：首反例max1主525+回退实际2但row/hour计1。将总2400滚动小时、单仓<=120（watchlist仍450/600s）统一在物理dispatch前原子reserve，失败/换端点均计，检查不足不得发回退。HostBanned本地阻断若无socket可独列非HTTP，不假计已发；真实attempt才入HB/request计。不能新设绕掉原共享总闸的私有计数器。<=1rps/单并发仍共享host_guard真实入口。
2. 同输入行在429/hourly暂停后以及restart必须续用该行已耗请求数，不能在报价入口reset重新获120；身份至少固定observer/source+行offset+内容hash，状态持久。改变输入内容或schema未知要failclosed而非误接另一行。最终UNKNOWN/完成后才新行可新预算。不要复杂旧journal重构，只为本P0预算/逐仓终结最小必要持久。
3. hourly持久账坏/半JSON/不可写/锁竞争异常不可吞掉后当0；reserve查上限+更新+fsync在同一锁里，读错/写失败明确GateTrip failclosed，不上网。初次部署旧版本没时间戳所以二级16:46:40Z后才重启，不能自动假0绕旧窗口。新代码未知账目录、hour_cap环境变量大于2400也不准抬硬上限。
4. HTTP403 archive不走600s同仓循环。免费publicnode失败可有界尝试drpc，剩预算不足或两源无结果时先durable UNKNOWN再提交该行；当前近端错误亦明确分类。429仍端点600s，不靠换IP绕429；未知安全异常保留原failclosed。已知mainnet.base.org525从S0端点池剔除/禁用，只S0范围，不对其它生产消费者写永久365天全主机ban；未知endpoint/key2不进入白名单。525失败回退仍纳入总/行预算。
5. UNKNOWN/cache/candidate已终结的必要输出flush+fsync，随后offset写flush+fsync/replace，必要目录fsync；失败不得假推进。HB保留真实输入行号/byteoffset/current_position+loop_index、暂停原因和真实budget余额。不要把旧单测只setmock异常称实120次取数。
6. 移除新测试rmtree清理，改每次独立唯一目录且保留证据；全部C2_RPC_GUARD_DIR/fixture/TMP在DATA。首read_new_positions新逻辑截断自动reset0、坏offsetload当0是旧残余，不扩大成全journal返修，但部署不能主动truncate/resetoffset且报告明确UNKNOWN/限制。
测试必须真实类链路（网络mock socket/SerializedRpc适配）证明limit1主525后不能发第二HTTP、limit2允许且总/行都2，limit120在第121前拒；总2400第2401包括轮换拒；小时边界/同一input暂停与2次restart续费、破损账阻断无HTTP、403两免费源失败UNKNOWN/offset推进且下一行能继续、429保存行不推进且STOP可打断；至少2个仓位第一UNKNOWN第二正常，别只mock整个pricer掩盖重置/attemptbug。两个二级反例都翻转。适量原相关测试+fixture长期存DATA，任何失败如实。
交付DATA/REPORT-S0-P0-PROGRESS-R2.md<=40行、manifest.json完整SHA/blob、diff.patch、实际tests.stdout/exit、部署文件列表/STOP规程/16:46:40保守窗口/回滚不offset倒退；三级不得真的部署。二级验后新机按原start_pipeline.sh启动，S1 sender不在授权内。
