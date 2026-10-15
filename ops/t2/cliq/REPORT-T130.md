[ESCALATE] T130：正式链真实预飞已执行，B与费用通过，UTC bootstrap阻断整体资格。

- 一页qualification：ops/c2/liq/QUALIFICATION-RH-FEE-R2-20261015T0448Z.md，包含39源/配置/依赖SHA、原mock/独审、实际15RPC原件、wei帽与t2命令草案。
- 真发送机同source4091/delivery72e54；15/16全局RPC，15响应id匹配无RPC error，39源前后全同；wallet key/lock/sign/submit/生产账写均0。
- estimateCREATE3204112/gas4165346/maxFee62706000/worst261192186276000 wei，CREATE帽余38807813724000 wei，扣成本及余额底线后余1207042916101195 wei。
- B签前PASS(98.964056ms、头推进51块并canonical核验)、nonce latest=pending318、余额及费用双边界均过；整体实际exit2/BLOCKED_DATA_GATES，不伪PASS。
- 唯一数据失败BOOTSTRAP_NOT_CURRENT_UTC_DAY_RECONCILE_REQUIRED：旧proof为10/14，当前10/15；生产ledger不存在，不填0、不写账、不篡旧证明日期。
- medium64065零RPC核当前UTC外部数据目录重建/既有证据及剩1call可证条件，至05:07，不改冻结钱代码，不自造正式接受链；只有一级最终ACCEPT后一级通知t2。
- census旧保守8GiB因每metadata revert预留16MiB而触帽；实际raw2,804,137,428B。原账保留，按04:20总帽扩批改保守帽128GiB，实际raw独立逐请求8GiB硬帽/144k逻辑/20rps/05:40不变。
- 该续跑随后SQLite读争用exit2，精确DB inode锁现空，原SHA与账不变在新run-after-lock-20261015T045257Z重启；不称分类完成、不抹UNKNOWN。分析high57160在途。
- M4新四fixture交付51657待核，已证同N主回放仍1/20。未新增官方feed或真钱发送。
- 证据根：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-rh-fee-real-readonly-20261015T044756Z/；root-rh-census-reserve-cap-20261015T044337Z/；root-rh-census-resume-after-lock-20261015T045257Z/。
