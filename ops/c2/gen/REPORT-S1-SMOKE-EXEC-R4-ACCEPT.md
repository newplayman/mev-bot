[DONE] S1 R4验收并提交，最终sender SHA冻结；新机同SHA两次签前预飞尚在推进，未发交易。

- R4仅取消spend API实例排除状态，改为本次调用的exclude_tx_hash参数；$0.50超费断路后公开费用API保留$0.50，正常/累计/幂等/restart/selector异常回归覆盖。
- 二级独立完整复跑101tests/15.530s/OK/exit0，四文件SHA与blob全复算相等；证据DATA/s1-smoke-exec-r4-20261013/parent-review/{tests.stdout,tests.exit,manifest-check.json}。
- 提交`bd6ce236`合入之前部分接受的R3-R2候选四文件与此次窄R4补丁；R3其它残余按一级16:13Z部分收口，不在R4扩大改动。
- sender SHA256 `822fd1382e827f3ad00e0e2e9adeb9f6240e025d2da8f7fcd661b65e8fe24dd6` / blob `9e431ffc4a559ac24012ff77b38d2de21d011641`。
- prelaunch_check SHA256 `3b52ef6c32740152f6d96933857b2cff4b4e436a4962583cb6bc3d56824985b3`（R3-R2不变）；完整manifest.r4.json与stage-check/r4-frozen.json冻结依赖/读预飞编排。
- production config SHA `95628b0c7512412c2b77b43386a330371532b44d77e60e05e226451c53f6c756`，LIVE=false/$4低值保持。
- actual UTC以工具为准；一级已在INBOX更正18:45Z等估算标签实际约16:00–16:25Z，内容有效。不以估算标签伪造65min间隔。

archive SKIP逐项论证（仅限定本次注定健康早退冒烟）：
1. 测试stdout的overall_pass=false来自预先构造SKIPPED_ENDPOINT的mock分类反例，rpc_requests=0；它不是新机实测。该分类测试正确保留PASS_WITH_SKIPS，不能当预飞完成证据。
2. prelaunch_check.py/check_e_historical_simulation使用旧块50293052+stateOverride+空calldata；目的为历史清算/fork场景，不是本次当前已部署合约的健康早退交易。未执行或SKIP均不称通用run_all PASS。
3. 本次必要依据来自已部署codehash/源码与artifact一致、当前链头固定块、非空真实仓位、真实构造calldata的eth_call返回NotLiquidatable=0xddeb79ba、nonce/余额/当前GPO L1上界、实际生产配置/ledger来源和停机开关。
4. MorphoLiquidator.sol:137–148在回调、资金余额检查与路由执行前读取仓位/价格，健康即revert；stateOverride历史清算成功与退出深度不是本次早退成立条件。不会因此放宽LIVE或成功清算的闸门。
5. 当前部署交易/回执仍须真实读到；免费drpc已有可用证据，若此次取不到即阻断，不能以历史检查“非必需”排除当前部署核验。
6. 新机scope读预飞会分别保留a/b/c/d真结果与sender所有必要技术闸，history列NOT_REQUIRED_FOR_EARLY_HEALTH_REVERT_SMOKE，不写SKIP为PASS，不声称通用historical overall_pass=true。
7. scoped必要项任一UNKNOWN/FAIL即整体不通过；二级仅在同代码/依赖/配置SHA两次都PASS且间隔≥65min后拟原文ESCALATE。现在未授权/未签名/未广播，仍非“真实发送演练通过”。

第一轮新机实证（actual UTC 2026-10-13T16:34:40.411Z完成）：
- stage=/home/ubuntu/base/c112/staging/s1-smoke-r3-20261013（仅stage替换候选，旧四文件r4-prechange备份保留）；r4-checks/first-20261013T1633Z保存a-d/position/sender-preflight/summary；所有SHA预检相等。
- a/b/c/d全PASS；45项allowance为0、9种contract token balance为0，stop本地模拟不签名；当前非空仓位与真实sender健康早退selector0xddeb79ba一致；scope整体PASS，不称通用historical run_all PASS。
- block52559953；owner nonce1/1；钱包余额19989266450208068wei=$50.29606885；当前GPO上界13453042764wei，unsigned交易预计总费用$0.0055693883（是上界估计，不是已付费用）。
- 本轮73次/累计125，剩125；PRE125/UPDATE125、原始响应125/125哈希相等、全HTTP200、min新PRE间隔1.004809s、key2=0。证据DATA/.../stage-check/{first.summary.json,first.audit.json,remote-first/}。
- 新机current-production-audit-exact.json重新按exact argv核S1 sender进程（旧substring扫描会把audit shell计入1，旧证据保留）；LIVE=false、生产三ledger stat-only，结果用于后续二级复核。
- 二次原生shell定时器PID12997 PPID1，最早17:39:41Z（first完成epoch+3900s向上取整），同manifest SHA5a7933f1c0c52a3501e05cd2ead2b1f28007bde01cecd5f4abe2261694508efa；不改代码/配置、不reset预算。退出自动notify，二级须再核raw/间隔后才写原文。
