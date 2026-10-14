[ESCALATE] 紧急observer只读核：3561437存活且cursor在推进，HB旧值不是块卡死；发现原c158不执行共享600s暂停，已备21行兼容补丁+7离线反例待一级批准，未改生产/S0/S1。

实际UTC 2026-10-14T00:42:47.729189+00:00。一级00:35紧急令下两次只读SSH，无新链RPC。00:35:00→00:35:50（49.946575s）：observer3561437 alive/单线程约46MiB，wchan hrtimer_nanosleep；cursor52572381→52572413=32块（.640685blk/s，仅50s窗口不外推稳态），updated_at00:35:50/失败0/gaps1。HB仍00:17:50/block52572024，健康脚本以HB算head_lag2317不能当实际cursor当前lag；本轮未新取链头，真实head lag仍UNKNOWN，cursor.head52573870也旧。进程未整段停止、不盲重启；S03539915/908277前后alive，R5/STOP没有写入。
静态c158 run1491–1519 catchup_to_head逐块循环、1570–1588在catchup返回后才HB，追赶长循环足以造成“HB16min未写”机制；不保证已跟上链头、也不把全等待归共享锁。回滚日志启动00:18:05 head52573869/cursor52572024；其中两次drpc eth_call HTTP429 77195B与408 77707B，属于免费大请求问题。旧stderr过往78–80KB408/429只历史，不当现在新增次数。
共享native endpoint_pauses.drpc=00:37:50.695820：第一快照余169.715s、第二余119.769s；S0 guard会拒该endpoint。关键原版observer不读取此共享pause：native drpc last_dispatch在50s内推进且observer gate drpc total_requests增加32/publicnode45；日志原版自己的backoff_until=0。故不能描述为“整个observer正在守600s暂停”，它还可继续drpc；HTTP success与各方法比例需完整原journal才证。
root独立反例：复原并核c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2；纯HostRateLimiter在now1000/pause_until2000仍记录drpc dispatch1000（0网络）。第一个验证脚本缺json执行namespace导致失败，原exit/stdout保留；v2补namespace新路径真实PASS。不隐去测试失败。
[NEED-APPROVAL] 请一级审21行新补丁（原c32→4fb7cb86d93b8c63769370c218ab2bbd44c400cb77a986e67c7a107f07b8d357）：HostRateLimiter先核数值/legacy until_epoch暂停（坏state failclosed），ConnectionGate遇EndpointPaused换合法未暂停端点而非socket；全部paused有限ALL_RPC_ENDPOINTS_EXHAUSTED。不改.56/1.05速率、cursor/gaps/方法权限或S0/S1/R5。7离线case实际过：数值/legacy暂停0grant+旧stateSHA不变；bool/NaN/缺until拒；drpc暂停只publicnode1次mockpost；全pause0post/有界失败，extra-field保留。先scan源/driver无禁删，所有证据新x；没有用源grep无匹配冒全部第三方0行为。
需批原因：既有00:03预授权仅default.56→1.0与条件回滚，原c32已在跑；本补丁改共享暂停读取/合法回退逻辑，属于不同生产变更。具体patch+源码+测试已可审。未获新一级批准不应用、不盲重启或清ban，观察与RPC-SPLIT审查继续。
全部原证/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-stale-urgent-ad8bf127866144e4b33400a28d45ec60：readonly-1/2.stdout/stderr/exit、independent-readonly-summary.json、c158-verified-original.py、pause-counter-v2.stdout/exit、observer-pause-review-proposal.py/.patch、proposal-test.stdout/exit、proposal-safety.*。无资金/私钥读取/签发/改端点配置/U26D操作。
RPC-SPLIT14267已退出，接下来立即验方法统计/官方限额适用范围与预算；high21324活性二轮继续01:00Z。对RPC-SPLIT必须补入“c158共享ban缺口”和大eth_call超2s408，不把全部问题只归总rps。下一T058。


## 三级误用历史报告路径的内容（原样保留，不属于T057原任务）

[DONE] 已准备 detached watchdog v2 与离线模拟测试，未连接生产、未读密钥、未部署或发起 RPC。

交付位于外置盘唯一准备目录 `observer-resync-freekey-combo-prep-28336908-a330-45e8-af55-1e239e435bcf-pj7a992j`：`detached_watchdog_v2.py`、`test_detached_watchdog_v2_mock.py`、`WATCHDOG-METADATA-V2.md`。v1/v2旧控制文件保留未改。

Watchdog 对已有 observer 做 detached 监视；每 30 秒轮询，fresh head 走 host_rpc_guard，滚动请求上限 120/h。头请求失败只记 UNKNOWN/age-bound；固定 10:15Z 与 11:45Z 记录趋势，不作为停机条件。只有连续 3 个 fresh raw lag >150 或 keyed HTTP 429 严格 >1%触发 observer-only stop；source/protected pins、PID argv、gap 快照和 pause dispatch 变化仍是完整性硬停条件。方法计数没有真实数据时标 UNKNOWN。

验证：`python3 -m unittest -v test_detached_watchdog_v2_mock.py`（5/5通过），AST parse、CLI `--help`通过。测试覆盖连续超阈停机、UNKNOWN重置连续计数、429/新增gap停机、raw/age-bound分离，以及累计 CU ledger 字节不变。

SHA-256：script `ce4bf126a5d5649fd00bf0d7761c3995c5c17583483186de097e88063989b103`；tests `1f19d8a72d396eb868f9d083d90c25694457fb3696b660d5bcceffbd7be926cd`；metadata doc `148cdf1b3dc357bc6cc36c27973c7fd609bfa9f95842674d48f61d1215ebe834`。

由 root 生成绑定实际 active run 的 metadata（特别是 PID/profile/cursor/source pins、gaps_sha256、现有累计 metrics 与 rate state）后审查并决定是否启动；本 agent 未启动监视器。
