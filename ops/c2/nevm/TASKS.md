# c2-nevm TASKS

| UTC | 任务 | 执行器 / 档位 / 理由 | 工作树 / PID / 截止 | 状态 | 证据 |
|---|---|---|---|---|---|
| 2026-10-11T15:11:39Z | NJ_MIDNIGHT Morpho Midnight 探针 | agy flash-medium；只读文档+公共RPC，边界清楚 | wt-c2nevm-nj-midnight / PID 19005 / 60min | RUNNING | ops/c2/nevm/NJ_MIDNIGHT/SPEC.md |
| 2026-10-11T15:11:39Z | NJ_JUSTLEND JustLend SBM V2 探针 | agy flash-medium；同上；选择理由:EVM/TRON开放清算，Term V2有团队backstop清算人、Powfi无资料,作后备 | wt-c2nevm-nj-justlend / PID 19022 / 60min | RUNNING | ops/c2/nevm/NJ_JUSTLEND/SPEC.md |
| 2026-10-11T15:11:39Z | NC T116 迁移盯守 | 无执行器(controller 94956) | 截止 2026-10-12T06:50Z | RUNNING(SHA校验阶段, U26D snapshot_final 956MB) | MIGRATE_T106/CONTROL_T116 |
| 2026-10-11T15:11:39Z | ND/NE/Sui触发器/额度探测 | 既有有限脚本 | ND 10/18; NE 10/14; Sui 11/10 | RUNNING | HANDOFF_CODEX_TO_C2_CN.md |
| 2026-10-11T15:27:42Z | NJ_JUSTLEND 验收 | 二级抽查:SHA 8/8 + 独立 TronGrid 白名单实查 | - | ACCEPTED NOT_CANDIDATE | REPORT-NJ_JUSTLEND.md |
| 2026-10-11T15:27:42Z | NJ_TERM Term V2 探针 | agy flash-medium;替补 JustLend(白名单淘汰) | wt-c2nevm-nj-term / PID 27663 / 60min | RUNNING | NJ_TERM/SPEC.md |
| 2026-10-11T15:37:58Z | NC T116 迁移 | 无执行器;二级验收 | U26D guard 3804591/collector 3804614, 截止 10/12 06:50Z | ACCEPTED_RUNNING(验收final_raw PASS) | REPORT-NC_MIGRATION.md |
| 2026-10-11T15:37:58Z | NC-BA 并行作业(Base5+Arc) | 二级自启(nc_launch 同工具,独立ba_data) | U26D PID 3895998, 15h | RUNNING | REPORT-NC_MIGRATION.md |
| 2026-10-11T15:54:10Z | NJ_MIDNIGHT 验收 | 二级抽查SHA+复算+链上6/7 | - | ACCEPTED CANDIDATE_WEAK | REPORT-NJ_MIDNIGHT.md |
| 2026-10-11T15:54:10Z | NJ_MIDNIGHT2 经济性+到期日历 | agy flash-medium;激励公式/净收益/到期日历 | wt-c2nevm-nj-midnight / PID 35011 / 60min | RUNNING | NJ_MIDNIGHT2/SPEC.md |
| 2026-10-11T16:05:10Z | NJ_TERM 验收 | 二级抽查SHA+原始事件 | - | ACCEPTED NOT_CANDIDATE | REPORT-NJ_TERM.md |
| 2026-10-11T16:06:11Z | N-K NAVI 崩盘日同梯队可行性 (C-002) | agy flash-high(一级指定起档);复用 ng3/ng_gas 本地数据+≤3000 公共 GraphQL 请求,Mac 轻量(<300MB,nice 10),与 C-002"U26D"不同:绝大部分离线 | wt-c2nevm-nk-navi / PID 40616 / 90min | RUNNING | NK/SPEC.md |
| 2026-10-11T16:17:29Z | NJ_MIDNIGHT2 验收 | 二级抽查SHA+合约行号 | - | ACCEPTED 现状NOT_CANDIDATE | REPORT-NJ_MIDNIGHT2.md |
| 2026-10-11T16:17:29Z | Midnight 10/30 到期待命 | 守护脚本 alert_midnight_1030.sh(10/31 00:30Z 通知);之后派 agy 读数 | 到期 2026-11-06 | STANDBY | REPORT-NJ_MIDNIGHT2.md |
| 2026-10-11T16:52:15Z | N-K 验收 | 二级抽查SHA+分层复算+日表交叉 | - | PARTIAL_ACCEPTED(结论更正) | REPORT-C-002_NK.md |
| 2026-10-11T16:52:15Z | N-K2 08/11与08/18盈利性 | agy flash-high;补崩盘日频率口径 | wt-c2nevm-nk-navi / PID 54934 / 90min | RUNNING | NK2/SPEC.md |
| 2026-10-11T17:09:40Z | N-K2 验收 | 二级复算两日合计+日表交叉 | - | ACCEPTED | REPORT-C-002_NK2.md |
| 2026-10-11T17:09:40Z | N-K3 91天逐日现金流/盈利日频率 | agy flash-high;笔数筛崩盘日无效,改逐日现金流 | wt-c2nevm-nk-navi / PID 62551 / 120min | RUNNING | NK3/SPEC.md |
| 2026-10-11T17:18:00Z | NC 远端 guard 崩溃处置 | 二级只读核实+新守护 | collector 3804614 仍存活;新增 guard_nc_main.sh | RUNNING(无 guard) | REPORT-NC_MIGRATION.md 更新节 |
| 2026-10-11T17:35:47Z | N-K3 验收+C-002 终报 | 二级复算日表/盈利日;汇总 N-K/K2/K3 | - | ACCEPTED;结论=低成本待命(待一级裁决) | REPORT-C-002.md |
| 2026-10-11T18:07:38Z | NAVI_TRIG 每日触发器(C-002 裁决:低成本待命) | agy flash-high;编码+离线测试+10/08、10/05 实跑对账;不写 Sui 交易代码 | wt-c2nevm-nk-navi / PID 96186 / 75min | RUNNING | NAVI_TRIG/SPEC.md |
| 2026-10-11T18:40:48Z | NAVI_TRIG 验收+部署 | 二级复测+U26D实跑 | Mac调度 PID 24448;截止 2026-11-30 | ACCEPTED_RUNNING | REPORT-NAVI_TRIG.md |
| 2026-10-11T22:08:00Z | NCV Base top-20 手验(窗口 00/04/08,后补 12/16/20) | agy flash-medium;只读 RPC;判据要求手验 | wt-c2nevm-nc-verify / PID 3552 / 100min | ACCEPTED(抽查3笔一致) | NCV/SPEC.md |
| 2026-10-11T22:00:00Z | NC 续跑(Base12/16/20+Arc) U26D PID 1174458 | 主作业与 ba 因 U26D 出网中断先后于 21:00-21:04Z 退出(Gnosis 仅 h00-h13/Base 00,04,08 完成);raise 上限 100k req/5GiB/12h 续跑 ba_data;Gnosis 不再续(判据已触发) | U26D t106_nc/run_ba2.sh | RUNNING | guards/guard_nc_ba2.sh |
| 2026-10-12T01:30:00Z | NC2 次级普查:Monad(143)/HyperEVM(999) 各 6h(10/11 12–18Z) | U26D 公共 RPC 限速(≤2/0.8 rps);工具加 LP 撤池 suspect 修正(Base 04 验证:17 笔剔除,headline 由 \$58k 降至 \$50.7)+ nc_launch 边界二分下界修复(Monad 旧块返回 null);PID Monad 1966941 / HyperEVM 1961401 | U26D t106_nc/{mon,hl}_data | RUNNING | guards/guard_nc2_*.sh |
| 2026-10-12T09:22:00Z | NDS ND每日摘要脚本+首份日报 | agy flash-medium;重启前因git EPERM启动失败,git恢复后重派 | wt-c2nevm-nc-verify / PID 33424 / 60min | RUNNING | NDS/SPEC.md |
| 2026-10-12T10:40:00Z | Sui触发器T108只读核实(新一级接手令) | 无执行器;ps+目录mtime+产物 | scheduler 53542/watcher 53543 存活(自10/11 12:59Z,运行21h36m);运行目录daily_t112最近写入=10/12 07:02Z(15:02+08);10/12 07:00Z槽位正常执行(exit 0,已通知);首条结果:10/11 suilend 0事件、navi 1事件,均PRICE_BLOCKED(count-only,价格不可得,设计如此);下一槽 10/13 07:00Z;无需重启 | OK_NO_RESTART | daily_t112/2026-10-12/{notification.txt,scheduler_exit.json} |
| 2026-10-12T10:50:00Z | NDS 验收 | 二级抽查:脚本输出与agy抽查表自洽,但抽查本身只证明'毛偏离-9999bps'重算一致;独立核对samples末行:V3池active_liquidity=0(NO_ACTIVE_LIQUIDITY)/quoter revert/@233无盘口,T085冒烟即DEGENERATE(有效比例0) | - | ACCEPTED(数字)+重大发现:N-D采集器自始有效报价0%,7天窗口作废,'无机会'不成立,判INSUFFICIENT非FAIL | nds/REPORT_CN.md |
| 2026-10-12T10:50:00Z | NDP N-D重选配对(Core价差≤30bps+EVM池liquidity>0可QuoterV2报价) | agy flash-medium;只读公共RPC/HL info | wt-c2nevm-nc-verify / PID 80996 / 60min | RUNNING | NDP/SPEC.md |
| 2026-10-12T11:40:00Z | NDP 验收 | 二级独立eth_call复算:agy报告的"@207严重失配/@255 quoter revert"是小数位错误(amountIn未换算);正确换算@207 200USDT0→2.322 WHYPE(均价86.1,与Core mid≈86.2差~7bps),@255池薄(2HYPE卖出均价70.9) | - | PARTIAL_ACCEPTED:选定@207/池0x337b…0c30(HyperSwap fee500);REPORT结论作废 | NDP/ |
| 2026-10-12T11:40:00Z | ND采集器现状 | 采集器09:13Z因盘EPERM崩溃(collector.log),已死;根因:pair_overlaps仅信spotMeta.evmContract,原生HYPE无→@207选不到 | 需补丁+重启 | DEAD | ND passive collector.log |
| 2026-10-12T11:40:00Z | NDF 采集器补丁(HYPE→WHYPE覆盖)+3min冒烟 | agy flash-medium;不改ART原文件,副本在wt ndf/;验收线有效比≥90% | wt-c2nevm-nc-verify / PID 24761 / 50min | RUNNING | NDF/SPEC.md |
| 2026-10-12T12:30Z | NDF 验收+7天采集启动 | 二级抽查diff(选择器0xbd21704a→0xc6a5026a、HYPE→WHYPE覆盖)+冒烟12/13;独立复算均价吻合 | Mac PID 60455 / F_20261012T121754Z / 终判10/19 12:18Z | ACCEPTED_RUNNING | NDF/REPORT_CN.md |
| 2026-10-12T12:30Z | C-003 N-C离线重算+停阶段3扫描 | 无执行器(二级直接用缓存副本重跑census,无新请求);hl/mon/arc均<\$500/日→放弃 | U26D nc3_offline/ | DONE | REPORT-C-003.md |
| 2026-10-12T12:30Z | base2 缩窗重启(2窗,14h,80000请求) | 二级操作 | U26D run_base3.sh | RUNNING | base2.log |
| 2026-10-12T12:30Z | NAVI 日跑在新tmux重启 | 二级 | Mac PID 62152,下次10/13 07:10Z | RUNNING | REPORT-C-003.md §3 |
| 2026-10-12T12:30Z | T108 补跑方案(明晨07:00Z写盘失败时) | 见REPORT-C-003 §3;重启由一级/用户 | - | PENDING_L1 | REPORT-C-003.md |
| 2026-10-12T12:45Z | 一级裁决:T108暂不重启 | 明早07:31Z一级核对产出;写盘失败则按REPORT-C-003 §3在U26D只读补跑(我执行);N-D新采集(PID60455)与base2补窗继续盯;base2守护guard_base2.sh | - | ACK | INBOX |
| 2026-10-12T17:35:00Z | base2 首窗(10/09 00Z)验收 | 二级读 U26D base2_data/base_20261009_00 result.json/summary.md:剔除疑似离群后 net \$25.7/窗(trimmed \$17/h),top1 0.21;9 笔离群(含 \$142k/\$278k 两笔,~1M gas、长尾代币)未能证实,按工具规则当定价伪影剔除(UNKNOWN,非 0);覆盖 PARTIAL | - | ACCEPTED:10/09 00Z 窗 <<\$150/h,对 10/10 窗 \$222/h 判"孤例";次窗(10/11 00Z)仍在跑,出结果后补记,Base 暂按"放弃定案"处理 | base2_data |
| 2026-10-12T17:45:00Z | 次级普查 PulseChain(369)6h 窗 10/11 12–18Z | 一级 17:30Z 批准;无执行器(运维启动);U26D 磁盘 89%/余 23G 已确认;代码副本 code_pulse 加 369 配置(llama=pulse;3 个免费公共 RPC 各 ≤1.5rps),不动在跑的 code/;上限 60000 req/3GiB/14h | U26D run_pulse.sh PID 1469962 / pulse_data / pulse.log | RUNNING | guards/guard_pulse.sh(Mac PID 59726) |
| 2026-10-12T19:45:00Z | base2 次窗(10/11 00Z)验收 | 读 U26D result.json/summary:剔除 12 笔离群后净 \$52.05,去 top3 \$34.5/h;top1 0.21;coverage PARTIAL | - | ACCEPTED:Base 00Z 两窗 \$17/h、\$35/h,远低于 \$150/h,10/10 \$222/h 判孤例 → Base 放弃定案(第三窗 10/11 12Z 仍在跑,仅作参考) | base2_data |
| 2026-10-12T19:45:00Z | PulseChain 中期数(阶段1-2 完整,离线重算不含失败扫描) | 二级 U26D nc3_offline/pulse(raw 复制,0 外部扩张);结果 NC3/result_pulse_offline.json | - | 净 \$211/6h,去 top3 tx \$22.7/h≈\$545/日(刚过 \$500 线),top1 合约 0.40、top3 0.81,5090 笔均 ≈\$0.04,54 个 bot;revert gas \$5.67(PARTIAL);**不 <\$200,不提前收口**,阶段3 失败扫描 705/2097 块,ETA≈20:40Z,完成后出终判,Polygon 顺延 | nc3_offline/pulse |
| 2026-10-12T19:45:00Z | N-D 10/12 日摘要 | nds/nd_daily.py 误读 F 格式(报 INSUFFICIENT,作废);改用 NDF/nd_daily_f.py 直接读 samples.jsonl | - | ND-F 10/12: n=2760 valid=2757, net>0=0, net_bps med -13.6/max -5.2 | NDF/nd_daily_f.py |
| 2026-10-12T21:50:00Z | PulseChain 终判 | 阶段3 COMPLETE(2097/2097);失败 gas \$11.7;trimmed 扣费后≈\$498/日,top1合约0.41/top3 0.81,均笔\$0.045 | - | **放弃**(REPORT-NC_PULSE.md) | NC3/result_pulse_final.json |
| 2026-10-12T21:50:00Z | base2 第三窗(10/11 12Z)验收 | summary.md:去 top3 \$53.2/h,top1 0.21,3 窗均 <\$150/h(\$17/\$35/\$53) | - | Base **放弃定案**(PARTIAL 覆盖) | base2_data |
| 2026-10-12T21:50:00Z | 守护漏报根因+修复 | pgrep -f 自匹配 ssh bash -c(guard_pulse/guard_base2 恒 fail-open,pulse 20:40Z、base2 已退出均未报);新 guard_remote_pid.sh(按PID读/proc cmdline,ssh失败6次/超时 [BLOCKED]);guard_local_pid.sh 用于本机 PID;已用死PID/活PID/不匹配三种情形测试 rc | 二级 | DONE | guards/ |
| 2026-10-12T21:55:00Z | Polygon(137)次级普查配置+启动 | agy flash-medium(默认档);**窗口由 6h 缩为 2h(10/11 12–14Z)**:实测每块回执≈590KB(65 tx/块),6h≈10.8k 块≈6.4GB 超 3GiB 上限且挤占 U26D(余23G);2h≈3.6k 块≈2.1GB;3 个免费RPC(publicnode/drpc/1rpc) | POLY/SPEC.md / agy PID 85814 / 守护 PID 85953 | RUNNING | POLY/REPORT.md |
| 2026-10-12T22:27:00Z | POLY agy 验收 | 二级直查 U26D:code_poly 含 137 配置(保留 drpc max_range100/1rps1.5 + 1rpc max_range10 rps1.0,publicnode 因 getLogs 403 被剔除)、poly_plan.json 与 run_poly.sh 与 SPEC 一致、`nc_launch` PID 2522374 存活(agy 退出未带走进程),stage2 800/4110(2h≈4110 块),盘余 23G | agy flash-medium 一次 | PARTIAL_ACCEPTED:配置/启动正确;缺 POLY/REPORT.md 交付物,不再追(二级已直查证据) | POLY/ |
| 2026-10-12T22:27:00Z | Polygon 普查守护 | guard_remote_pid.sh u26d 2522374(8h 超时 [BLOCKED]) | 本机 | RUNNING | guards/ |
| 2026-10-13T03:05:00+08 | Polygon 终判 | 阶段3 COMPLETE;55 笔循环、top1 合约 0.89、trimmed≈\$20/h | - | **放弃**(REPORT-NC_POLY.md) | NC3/result_poly.json |
| 2026-10-13T03:10:00+08 | Avalanche(43114)普查配置+启动 | agy flash-medium(默认档,首次);6h窗10/11 12–18Z(C链块稀疏≈2.4KB/块,产物<100MB);publicnode 为唯一支持 getBlockReceipts 的免费端点;spec 强调缺 REPORT.md=失败 | AVAX/SPEC.md / agy PID 90854 / 守护 | RUNNING | AVAX/REPORT.md |
| 2026-10-13T03:25:00Z | ND-F 采集器退出(MAX_ERRORS)处置 | 错误分类(manifest 50340 条):SSL 握手超时 141+EOF 4(集中在 03:01–03:02Z,5 连败触发)、-32005 rate limit 225(14.7h,≈0.4%,50rpm)、-32603 invalid block 251;根因=Mac 经 TUN/代理访问 rpc.hyperliquid.xyz 的 TCP connect 全超时(解析为 198.18.x fake-ip,绕 DNS 仍不通),api.hyperliquid.xyz 与 U26D 直连正常;nodeflare 备用端点比官方慢约 6 块(≈6s)→不用(会让 EVM 池价 stale 失真)。处置:采集器迁 U26D(官方端点,不烧 IP:rpc_per_minute 50→40,max-errors 5→75),HOURS=153.2 保持终判 10/19 ≈12:25Z | U26D PID 3769684(run_f2_u26d.sh 包装 3769677),数据 /home/u00/mev-research/nevm/ndf/F2_20261013T030642Z,CONFIG_F2.json,日志 collector_f2.log | RUNNING | guards/guard_remote_pid.sh(8h→160h) |
| 2026-10-13T03:25:00Z | ND-F 分段说明 | 段1 Mac F_20261012T121754Z 12:17:54Z–03:02:45Z(有效 ≈14.75h,n≈3.5k+);空窗 03:02:45–03:06:42Z(≈4min);段2 U26D F2_20261013T030642Z。终判须合并两段;日摘要需 rsync 段2 回 Mac 或在 U26D 跑 nd_daily_f.py;段2 大小估 ≈3.4GB/7d | - | NOTE | NDF/ |
| 2026-10-13T03:25:00Z | AVAX agy 验收 | 二级直查 U26D:code_avax 含 43114(avax_official max_range 2048 rps1.0,getBlockReceipts 自动禁用;avax_publicnode max_range 1000 rps1.0 提供 receipts),plan/run 脚本与 SPEC 一致,PID 3823134 存活(etime 3:18),stage1 chunk 2/6;REPORT.md 已交(15 行);窗口 21622 块;盘余 22G | agy flash-medium 一次 | ACCEPTED | AVAX/REPORT.md |
| 2026-10-13T03:25:00Z | Avalanche 守护 | guard_remote_pid.sh u26d 3823134(14h 超时 [BLOCKED]) | 本机 | RUNNING | guards/ |
| 2026-10-13T04:40:00Z | N-R 全链重判(用户纠正:低收益≠放弃,看增量成本+资金占用 vs 净收益) | agy flash-medium(默认档,首次);自包含 spec 含新标准、5 字段、数据表(来自 NC3 结果与各 REPORT)、仅离线;Avalanche 普查未出→PENDING 待补;**上轮 Pulse/Polygon/Base"放弃"结论作废待重判**(原判依据是低收益/集中度,与新标准不符) | NR/SPEC.md / agy PID 51906 / 守护 | RUNNING | REPORT-NR-RECHECK.md |
| 2026-10-13T04:55:00Z | N-R 验收 | 二级抽查:机器人数/净额/\$16.8 成本与原始 JSON 一致;**纠错**:Base 开发量/备付额误用 S1 清算合约(改 UNKNOWN)、Polygon 待命理由混淆普查成本(改结网);加二级复核节 | agy flash-medium 一次 | PARTIAL_ACCEPTED(已改正);6 结网/2 待命/0 放弃;Avalanche PENDING;旧 Pulse/Polygon/Base"放弃"作废 | REPORT-NR-RECHECK.md |
| 2026-10-13T05:20:00Z | N-R 成本口径复核(用户 05:00Z 新规:按链全队分摊,年化专用成本>全策略年均收益才关停) | 二级直接计算,无执行器;REPORT-NR-RECHECK.md 汇总表加列+§5 | - | 8 条链现状日常成本均 $0(U26D 共用+免费 RPC),无一触发关停;专用节点情景下 HyperEVM/Monad 无法承担 $6.1k/年 | REPORT-NR-RECHECK.md §5 |
| 2026-10-13T05:25:00Z | 执行器切换+守护重起(用户 05:28Z) | 二级→codex sol,三级→luna high,不再派 agy/Haiku;本线守护全部用 daemonize.py(新会话)重起:Avalanche 守护 94269、ND-F 守护 94273、Midnight 提醒 94277、NAVI 日跑 94294;旧 5459/95021/43278/62152 已停 | - | DONE | guards/daemonize.py,HANDOFF_20261013T0520Z.md |
| 2026-10-13T05:25:00Z | NRF 零本金可行性(一级 05:15Z) | spec 已写(NRF/SPEC.md)、数据已拷;**未派**(用户令不再派 agy;待新二级改 luna high 派) | - | PENDING_DISPATCH | NRF/SPEC.md |
| 2026-10-13T05:29:52Z | NRF 零本金可行性 | codex gpt-6-luna high（用户最新执行层指定） | wt-c2nevm-nrf-20261013 / PID 5516 / 守护6043 / 截止07:40Z | RUNNING；初次启动5093缺launch脚本已修复 | NRF/luna-high.log；验收后带回 REPORT-NR-FLASH-FEASIBILITY.md |
| 2026-10-13T05:29:52Z | N-E 新口径终裁准备 | 二级报告/只读核实 | watcher62104；10/14 07:00Z | PREPARED；旧 ABANDON_PROXY 标签失效，收益 UNKNOWN 不能当0 | REPORT-NE-FINAL-PREP.md |
| 2026-10-13T05:34:23Z | C005 三级执行器再调整（用户05:40Z） | 后续新活 agy gemini-3.8-flash-medium；同任务失败一次才high并记理由；不可用ESCALATE | NRF5516/守护6043继续当轮；不再派codex新活 | APPLIED | REPORT-C005-EXECUTOR-SWITCH.md；PROTOCOL末节 |
| 2026-10-13T05:44:36Z | NRF5516初轮验收 | 二级抽查+Polygon独立复算 | 5516/6043已退出，原文和证据已归档 | PARTIAL；原子六链UNKNOWN；RPC预算/日志事故ESCALATE；N-R库存列改UNKNOWN | REPORT-C006-NRF-ACCEPTANCE.md |
| 2026-10-13T05:44:36Z | NRF二轮最终验收复核（纯离线） | agy gemini-3.8-flash-medium（最新用户默认档） | wt-c2nevm-nrf-audit-20261013 / PID26678 / 守护27054 / 截止06:45Z；初始25812启动未留输出已替换 | RUNNING；无网络RPC，不做第三轮 | NRF_AUDIT/SPEC.md,agy-medium.log |
| 2026-10-13T05:57:10Z | NRF二轮最终验收 | agy medium一次；二级复跑数值+26行原文去重核对；纠正部分接受，不做第三轮 | 26678/27054已退出 | PARTIAL_ACCEPTED_FINAL；六链原子/本金UNKNOWN；已证Polygon调用>=48/间隔0.579s，ESCALATE | REPORT-C007-NRF-FINAL.md；REPORT-NR-FLASH-FEASIBILITY.md |
| 2026-10-13T05:57:10Z | ND-F两段2026-10-13日摘要（进行中日快照） | agy gemini-3.8-flash-medium默认档 | wt-c2nevm-nrf-audit-20261013 / PID43369 / 守护43993 / 截止07:00Z | RUNNING；仅读取采集文件，无新RPC | NDF_DAILY/SPEC.md,agy-medium.log |
| 2026-10-13T06:21:51Z | ND-F合并当日摘要验收 | agy medium一次+二级原样复跑/20行小修/跨日复跑 | 43369/43993已退出；观测截止05:55:52Z | ACCEPTED_SNAPSHOT：记录1916，新鲜1905，正0；有效测量gap15.4min；非全日/非七天终判 | REPORT-C008-NDF-DAILY.md；NDF_DAILY/SUMMARY.json |
| 2026-10-13T07:51:07Z | NAVI10/12触发经济性评估（用户07:48Z） | agy gemini-3.8-flash-medium默认档 | wt-c2nevm-nrf-audit-20261013 / PID18303 / 守护18624 / 截止09:10Z | RUNNING；已有原始数据只读，gas不可双扣，资本/可达收益UNKNOWN需论证 | NAVI_REVIEW/SPEC.md,agy-medium.log；REPORT-NAVI-TRIGGER-20261012.md |
| 2026-10-13T07:51:07Z | T10810/13槽位完整性审计（用户07:48Z） | agy gemini-3.8-flash-medium默认档 | wt-c2nevm-t108-audit-20261013 / PID18446 / 守护18740 / 截止08:35Z | RUNNING；纯离线14raw/SHA/页游标/UTC边界；估值UNKNOWN不当0 | T108_AUDIT/SPEC.md,agy-medium.log；REPORT-T108-20261013-INTEGRITY.md |
| 2026-10-13T08:00:33Z | T10810/13槽位完整性验收 | agy medium一次+二级实际复跑/17行边界小修复跑 | 18446/18740已退出 | ACCEPTED_CONFIGURED_EVENT_SCOPE；14SHA/页游标/窗口通过；Suilend10/7tx、NAVI53/53tx；PRICE_BLOCKED | REPORT-C010-T108-ACCEPTANCE.md；REPORT-T108-20261013-INTEGRITY.md |
| 2026-10-13T08:07:56Z | NAVI触发medium初验 | agy gemini-3.8-flash-medium一次；review.py实际复跑 | 18303/18624退出 | PARTIAL_ACCEPTED指标；FAIL经济结论一次：gas双扣/无来源净区间与节点价/赞助误认/单策略成本倒挂 | NAVI_REVIEW/agy-medium.log；REPORT-C011-NAVI-FIRST.md |
| 2026-10-13T08:07:56Z | NAVI触发二轮最终修正 | agy gemini-3.8-flash-high（同任务medium经济结论一次真实验收失败，见上行） | wt-c2nevm-nrf-audit-20261013 / PID28998 / 守护29329 / 截止09:10Z | RUNNING纯离线；两轮后部分接受UNKNOWN，不第三轮 | NAVI_REVIEW/SPEC-R2.md,agy-high.log |
| 2026-10-13T08:21:14Z | NAVI触发二轮最终验收 | agy high（medium经济结论一次失败后升档）+二级源/本线复跑 | 28998/29329退出 | PARTIAL_ACCEPTED_FINAL；触发模型YES/新人复现及可达净收益token本金UNKNOWN；WATCH基建0/执行待命；不第三轮 | REPORT-C012-NAVI-FINAL.md；REPORT-NAVI-TRIGGER-20261012.md |
| 2026-10-13T10:45:01Z | Avalanche六小时普查退出初验 | 二级原log/manifest/目录核验 | U26D3823134退出；exit1/40000请求到顶/10:37:15Z | PARTIAL_BUDGET_STOP；无result.json，不作完整窗口判定 | REPORT-C013-AVAX-BUDGET-STOP.md |
| 2026-10-13T10:45:01Z | AVAX缓存离线核验/完整子窗可行性 | agy gemini-3.8-flash-medium默认档 | wt-c2nevm-t108-audit-20261013 / PID20080 / 守护20359 / 截止12:00Z | RUNNING零新增RPC；stage3覆盖/经济数/预算补齐计划 | AVAX_FINAL/SPEC.md,agy-medium.log；REPORT-NC_AVAX.md |
| 2026-10-13T11:14:08Z | AVAX离线medium初验 | agy medium一次+二级complete/failure缓存独立复算 | 20080/20359退出 | PARTIAL_ACCEPTED覆盖17937/21622及506失败；FAIL经济/续跑方案一次：缺子集复算/LP分母/未来timestamp/预算矛盾 | REPORT-C014-AVAX-FIRST.md；AVAX_FINAL/agy-medium.log |
| 2026-10-13T11:14:08Z | AVAX二轮最终离线校正 | agy gemini-3.8-flash-high（同任务medium一次实际验收失败） | wt-c2nevm-t108-audit-20261013 / PID36082 / 守护36402 / 截止12:20Z | RUNNING零新RPC；补准确审核方案，不抬预算或重启；不第三轮 | AVAX_FINAL/SPEC-R2.md,agy-high.log |
| 2026-10-13T11:45:51Z | AVAX high通信失败与新裁决 | agy high36082退出，grpc2/Remote end closed；一级11:42Z令拆短仍agy | 36082/36402退出 | TRANSPORT_FAIL；净额UNKNOWN；不回退codex；新裁决允许拆单继续 | AVAX_FINAL/agy-high.log；REPORT-C015-AVAX-SHORT-DISPATCH.md |
| 2026-10-13T11:45:51Z | AVAX短单S1脚本修复+<=100candidate样本 | agy gemini-3.8-flash-medium（一级11:42Z短单新裁决） | wt-c2nevm-t108-audit-20261013 / PID68485 / 守护69210 / 18min软截止20min上限≈12:05Z | RUNNING纯离线；不全量；后接S2 | AVAX_SHORT/S1/SPEC.md,agy-medium.log |
| 2026-10-13T11:45:51Z | AVAX短单PLAN累计预算/待审resume.sh | agy gemini-3.8-flash-medium（一级11:42Z短单新裁决） | wt-c2nevm-nrf-audit-20261013 / PID68966 / 守护69335 / 18min软截止20min上限≈12:05Z | RUNNING仅读代码/缓存；不抬预算/启动 | AVAX_SHORT/PLAN/SPEC.md,agy-medium.log |
