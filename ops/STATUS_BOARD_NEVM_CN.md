# 状态板：t2-nevm（非 EVM 链竞争实测）

| UTC | 任务 | 状态 | 证据 |
|---|---|---|---|
| 2026-10-09 16:30Z | N-000/N-001/N-002/N-003 | 一级已下达，待用户启动 t2-nevm | ops/t2/nevm/INBOX.md |
| 2026-10-09 16:15:19Z（本机时间，存在时间差） | T-000 | [DONE] 接手对账完成；按本轮用户指令停止，等待 INBOX 提醒 | ops/t2/nevm/REPORT-T000.md；tip e4b610c8 |
| 2026-10-09 16:18Z | N-001 六链 / N-002 顺接 | 进行中：六个 agy 进程已核实存活；解除等待，逐链核验完成即采集，SEI 优先 | ops/t2/nevm/TASKS.md；ops/t2/nevm/N001/hosted-pids.txt |
| 2026-10-09 17:12Z | N-004 SOL版本 | [DONE] 单一v1请求数据集；169/600-slot快照版本分布已复跑；N-002继续 | REPORT-T004.md；81772077；enriched_v1_corrected_20261009_165914/summary.json |
| 2026-10-09 17:16Z | N-001 / N-002 | [DONE] 桌面汇总35fd69b9；N-002继续，XLM24PSU采集完成待净额审计，其余采集中 | REPORT-T001.md；N001_DESK_CN.md；各chain N002_STARTED修订marker |
| 2026-10-09T17:25:17Z | N-002 / HANDOFF | [ESCALATE] 轮换交接；后台5链有界采集继续，XLM3账户级正净例已复核但群体收益未完成 | REPORT-T002.md；HANDOFF_20261009T1722Z.md；STATE_20261009T1722Z.json；8a5d2e48 |
| 2026-10-09T18:06:49.278759+00:00 | N005执行器成本纪律 | [DONE] 新规则已落实派工；统一脚本watcher待交付，二级不轮询 | REPORT-T005.md；N005/SPEC.md；tmux nevm-cost-watcher-build |
| 2026-10-09T19:13:02.933910+00:00 | N006逐链会计/N003 | [DONE] 派工：SOL/XRPL/SEI+已完成XLM flash-high运行，SUI/STRK脚本接续；逐链行待三笔抽查 | REPORT-T006.md；N006/DISPATCH_PROOF.txt；N003_CENSUS_CN.md |
| 2026-10-09T19:39:02.210137+00:00 | N007 / N003四链 | [ESCALATE] 第一轮raw抽查完成，四行保守填入；整表四链并行退修，G1–G4待证 | REPORT-T007.md；N007_T2_REVIEW_CN.md；N007/*-STARTED.json |
| 2026-10-09T19:44:11.015241+00:00 | N007-SEI第二轮 | [DONE] 有限T2c附录验收：6h成功减gas0.12011913USD；严格净利/闸门待证 | REPORT-T008.md；SEI-T2-ROUND2-original.log；源0acafeae |
| 2026-10-09T19:46:24.393117+00:00 | N007-XRPL第二轮 | [ESCALATE] 三排除金额核实，成交/资产覆盖及价格窗口仍缺口；N003 UNKNOWN | REPORT-T009.md；N007_XRPL_ROUND2_REVIEW_CN.md；源d1176f28 |
| 2026-10-09T19:50:21.835710+00:00 | N008六链上界优先 | [DONE] 五链agyhigh实跑，STRK脚本接续；XRPL30min一次终裁无复审，结果待通知 | REPORT-T010.md；N008/DISPATCH_PROOF.txt；N003最新上界表 |
| 2026-10-09T20:01:38.539666+00:00 | N008-XRPL/SUI | [DONE] 上界8357991.95/925356501.78USD/day，均不能判关；XRPL不再复审，SUI已有会计接续 | REPORT-T011.md；N008/T2-REGISTER-AMOUNTS.log；N003 |
| 2026-10-09T20:09:49.117605+00:00 | N009重算 | [DONE] 六链循环A正净差任务已派，旧N008数字作废；随后N010取消绝对门槛 | REPORT-T012.md；N009/DISPATCH_PROOF.txt |
| 2026-10-09T20:09:49.117605+00:00 | N010/STRK原样本 | [DONE] 一份agy medium六链成本/FOMO研究实跑；STRK三raw复核过、整表待证；不再100USD判关 | REPORT-T013.md；N010/DISPATCH_PROOF.txt；N003 |
| 2026-10-09T20:25:10.591897+00:00 | N009六链/N010 | [ESCALATE] 六链限定登记；SUI/SOL/STRK原截止内修订已派；成本与可达/FOMO未知，不作三档终裁 | REPORT-T014.md；N003；N010/T2_ACCEPTED_RESULT.json |
| 2026-10-09T20:28:02.174710+00:00 | N011代理/报价 | [DONE] 单一agy medium已派30min，N003三列口径已更新，数字待验收 | REPORT-T015.md；N011/DISPATCH_PROOF.txt |
| 2026-10-09T20:38:07.342060+00:00 | N009修订截止 | [ESCALATE] 三rc124；STRK部分raw接受/循环UNKNOWN，SOL与SUI总体未验收，未重启；N011继续 | REPORT-T016.md；T2-TIMEOUT-AUDIT.json；N003 |
| 2026-10-09T20:42:42.308076+00:00 | N011/N012 | [DONE] 六链代理复算/N003三列已填，报价错误修正；SOL/SUI luna medium45min已派，STRK一级待命停止投入 | REPORT-T017.md；N011/T2_ACCEPTED_RESULT.json；N012/DISPATCH_PROOF.json |
| 2026-10-09T20:53:59.052669+00:00 | N012/六链初版 | [DONE] SOL285候选子集61357.26/day去1%32548.89；SUI总上界UNKNOWN；六链含代理/报价/待命初判交一级 | REPORT-T018.md；N003；N012/T2-ACCEPTANCE.json |
| 2026-10-09T20:58:10.528373+00:00 | N013 | [DONE] 五链一级暂定低成本待命；仅SOL luna medium60min深挖已派，21:56:39Z截止 | REPORT-T019.md；N013/STARTED.json；N003 |
| 2026-10-09T22:04:42.273813+00:00 | N013 SOL | [DONE] 截止前完整交付已验收；gross61357.26/已知净1096.88/day，5signer10–300/day；DLMM小额类可复核，可达UNKNOWN | REPORT-T020.md；N013_SOL_DEEPDIVE_CN.md；N013/T2-VERIFY.log |
| 2026-10-09T22:07:49.724228+00:00 | N014 | [DONE] SOL一级初判待命；最后单agy high14画像已派30min，完成验收后HANDOFF收工 | REPORT-T021.md；N014/STARTED.json；N003 |
| 2026-10-09T22:19:57.680391+00:00 | N014/HANDOFF | [DONE] 14画像+3raw已验收；1样本0fail/0tip/小本金303.06day，可达UNKNOWN；六链待命今晚收工 | REPORT-T022.md；HANDOFF_20261009T2219Z.md；N014/T2-VERIFY.log |
| 2026-10-10T11:35:00.800145+00:00 | 升级阶梯v2 | [DONE] PROTOCOL/INBOX已核对；下个新任务每档1次，失败证据登记；六链继续待命 | REPORT-T023.md；TASKS.md |
| 2026-10-10T20:43:42.860593+00:00 | N015六链广覆盖 | [DONE] 六个flash-medium执行器实跑，各45min独立守护；交付待验收，按新授权持续补派>=3 | REPORT-T024.md；N015/T2-LAUNCH-VERIFY.json |
| 2026-10-10T20:58:02.042217+00:00 | N015-HyperCore验收 | [DONE] medium因硬编码/缺raw receipt FAIL；high45min已接续，其余5项运行 | REPORT-T025.md；HYPERCORE/T2-MEDIUM-FAIL.json |
| 2026-10-10T21:00:36.572511+00:00 | N015-TRON/TON | [DONE] 两链3排除raw已核，严格普查未验收；各high45min接续，旧数字不合入 | REPORT-T026.md；各T2-MEDIUM-FAIL.json |
| 2026-10-10T21:01:41.361240+00:00 | N015-Aptos | [DONE] 3raw gas核实，但strict闭环/top1未证；high45min接续，纠正先前运行计数 | REPORT-T027.md；APTOS/T2-MEDIUM-FAIL.json |
| 2026-10-10T21:12:24.387271+00:00 | N015-HyperCore high | [DONE] 3receipt已核，签名者Aout0；高档仍硬编码strict误判，luna medium45min实现已接续 | REPORT-T028.md；HIGH/T2-HIGH-FAIL.json |
| 2026-10-10T21:17:35.579215+00:00 | N015-HyperCore/NEAR/第二批 | [DONE] 三缓存限定验收0/3非总体0；NEAR high取证/Algorand medium接续45min，>=3运行核实 | REPORT-T029.md；T2-RUNNING-AFTER-T029.json |
| 2026-10-10T21:23:13.758739+00:00 | N015三high验收 | [DONE] TRON交集必空/TON固定false/Aptos未用owner+dust拒收；三luna medium45min实施接续，>=3实跑 | REPORT-T030.md；T2-RUNNING-AFTER-T030.json |
| 2026-10-10T21:30:02.375671+00:00 | N015四链/第二批 | [DONE] TON/Aptos/NEAR/TRON限定raw验收；Cosmos medium拒收high接续；Hydration/Cardano/MultiversX medium首档实派，5运行>=3 | REPORT-T031.md；T2-RUNNING-AFTER-T031.json；四份T2_ACCEPTED_RESULT |
| 2026-10-10T21:37:01.506185+00:00 | N015-Algorand | [DONE] medium严格普查拒收，3raw局部证据/SHA已核；ASA盈利+native手续费反例复现；high45min实派，5运行>=3 | REPORT-T032.md；T2-MEDIUM-FAIL.json；T2-RUNNING-AFTER-T032.json |
| 2026-10-10T21:42:35.112952+00:00 | N015-MultiversX | [DONE] 三raw与原始批次核实；owner库存误判复现，medium拒收；high45min实派，4运行>=3 | REPORT-T033.md；T2-MEDIUM-FAIL.json；T2-RUNNING-AFTER-T033.json |
| 2026-10-10T21:44:40.998529+00:00 | N015-Cosmos high | [DONE] 3raw actor gross/fee核实；未成交订单+无A出赠款误判复现，高档拒收；luna medium45min实派，4运行>=3 | REPORT-T034.md；HIGH/T2-HIGH-FAIL.json；T2-RUNNING-AFTER-T034.json |
| 2026-10-10T21:46:34.511077+00:00 | N015-Algorand/Flow | [DONE] high三组递归账本有限验收；内部金库净2703raw归属UNKNOWN，未合通用engine；Flow medium45min实派，4运行>=3 | REPORT-T035.md；HIGH/T2_ACCEPTED_RESULT.json；FLOW/STARTED.json |
| 2026-10-10T21:48:30.865115+00:00 | N015-Hydration | [DONE] 3hex一致性核实/解码UNKNOWN；严格0等硬编码、1508覆盖未证，medium拒收；high45min实派，4运行>=3 | REPORT-T036.md；T2-MEDIUM-FAIL.json；T2-RUNNING-AFTER-T036.json |
| 2026-10-10T21:51:08.786942+00:00 | N015-Cosmos/Cardano/Tezos | [DONE] Cosmos luna3raw ledger有限验收、净额UNKNOWN；Cardano rc3无交付high接续；Tezos medium45min实派，4运行>=3 | REPORT-T037.md；COSMOS/LUNA_MEDIUM/T2_ACCEPTED_RESULT.json；T2-RUNNING-AFTER-T037.json |
| 2026-10-10T21:52:36.670180+00:00 | N015-MultiversX high | [DONE] 3冻结raw核实；跨shard空SCR+重复event仍strict反例复现，高档拒收；luna medium45min实派，5运行>=3 | REPORT-T038.md；HIGH/T2-HIGH-FAIL.json；T2-RUNNING-AFTER-T038.json |
| 2026-10-10T22:01:15.384628+00:00 | N015-Flow/MultiversX/IOTA | [DONE] MultiversX3raw operations有限验收UNKNOWN2/失败1；Flow原AST gate误判拒收high接续；IOTA medium45min实派，5运行>=3 | REPORT-T039.md；两T2验收证据；T2-RUNNING-AFTER-T039.json |
| 2026-10-10T22:04:50.905550+00:00 | N015-Tezos | [DONE] 3raw精确资产/operation账本核实；failed+dust1e9误判复现，medium拒收；high45min实派，4运行>=3 | REPORT-T040.md；T2-MEDIUM-FAIL.json；T2-RUNNING-AFTER-T040.json |
| 2026-10-10T22:07:29.452252+00:00 | N015-Cardano/Hydration/Neo | [DONE] Cardano16SHA/3守恒有限验收；Hydration high rc3旧文件拒收luna接续；Neo medium45min实派，4运行>=3 | REPORT-T041.md；两验收证据；T2-RUNNING-AFTER-T041.json |

| 2026-10-10T22:12:02.718148+00:00 | t2-nevm | [DONE] T042 Hydration三hex一致性有限验收/6tests OK，整体UNKNOWN；Stacks medium接续，实际3在跑；Flow/Tezos退出待下一批验收 | REPORT-T042.md |

| 2026-10-10T22:14:29.987037+00:00 | t2-nevm | [DONE] T043 Flow/Tezos各3raw与11/7测试部分接受，全链UNKNOWN；Kadena/Vaulta medium实派，5实际运行 | REPORT-T043.md |

| 2026-10-10T22:21:32.096959+00:00 | t2-nevm | [BLOCKED] T044 Neo3raw核实但strict gate拒收；Kadena/Vaulta/IOTA agy429无交付；仅Stacks运行，4high排队23:01:31Z脚本恢复，不转模型绕配额 | REPORT-T044.md |

| 2026-10-10T22:28:00.709995+00:00 | t2-nevm | [BLOCKED] T045 Stacks429无交付，231缓存文件保留未验收；模型实际0，四high+Stacks同档medium共5排队23:01:31Z脚本恢复 | REPORT-T045.md |

| 2026-10-10T23:01:51.765843+00:00 | t2-nevm | [DONE] T046配额恢复后五执行器+五watcher实际在跑；四high/Stacks medium，统一截止23:46:31Z；研究交付尚未验收 | REPORT-T046.md |

| 2026-10-10T23:09:22.922559+00:00 | t2-nevm | [DONE] T047 Stacks3raw已核但noDEX误判/13vs8/owner归属拒收；high45min冻结修复已实派，4实际运行 | REPORT-T047.md |

| 2026-10-10T23:11:13.490961+00:00 | t2-nevm | [DONE] T048 Neo high3raw NFT/owner/fee及6tests有限验收，全链UNKNOWN；ICP medium实派，5实际运行 | REPORT-T048.md |

| 2026-10-10T23:15:38.025246+00:00 | t2-nevm | [DONE] T049 Kadena8HTTP/IOTA3raw gas+calls有限验收，全链UNKNOWN；Waves/Ergo medium实派，4实际运行 | REPORT-T049.md |

| 2026-10-10T23:17:16.661707+00:00 | t2-nevm | [DONE] T050 Vaulta3raw历史锚点/授权/转账/资源有限验收，全部窗口外，窗口收益UNKNOWN；Zilliqa medium实派，5实际运行 | REPORT-T050.md |

| 2026-10-10T23:26:11.527878+00:00 | t2-nevm | [DONE] T051 ICP/Ergo3raw有限验收，全链UNKNOWN；Stacks high无交付→luna medium冻结，Radix/Koinos medium接续，5实际运行 | REPORT-T051.md |

| 2026-10-10T23:29:13.176791+00:00 | t2-nevm | [DONE] T052 Stacks luna冻结raw/截断/owner缺口有限验收，实际6tests，全链UNKNOWN；Mina medium实派，5实际运行 | REPORT-T052.md |

| 2026-10-10T23:38:44.494508+00:00 | NEVM T053 | [DONE] Koinos原始资源账本有限接受，全链经济UNKNOWN；Hedera medium实派，当前4个执行器在跑，watcher接续 | REPORT-T053.md |

| 2026-10-10T23:40:54.471150+00:00 | NEVM T054 | [BLOCKED] Zilliqa medium rc3无交付，high已实派；原始3响应核实，全链经济UNKNOWN，当前5实际执行器 | REPORT-T054.md |

| 2026-10-10T23:46:57.662008+00:00 | NEVM T055 | [BLOCKED] Radix三raw/4tests已核，owner反例拒收旧循环/净额；high冻结修复实派，当前5执行器 | REPORT-T055.md |

| 2026-10-10T23:49:09.731888+00:00 | NEVM T056 | [DONE] Waves267SHA/61block/530tx有限接受，311非native费用结论纠正；BCH首档实派，当前4执行器 | REPORT-T056.md |

| 2026-10-10T23:51:45.440821+00:00 | NEVM T057 | [DONE] Zilliqa两轮RPC有限接受；Hedera净额拒收high冻结修，Polkadot medium实派，当前4执行器 | REPORT-T057.md |

| 2026-10-10T23:53:03.998519+00:00 | NEVM T058 | [DONE] Mina25raw/60commands有限接受，费用及全链经济UNKNOWN；ICONmedium实派，当前5执行器 | REPORT-T058.md |

| 2026-10-10T23:55:11.636961+00:00 | NEVM T059 | [DONE] Radix两轮manifest/fee有限接受，全链经济UNKNOWN；Aeternity medium实派，当前5执行器 | REPORT-T059.md |

| 2026-10-10T23:59:21.199186+00:00 | NEVM T060 | [DONE] Hedera两轮raw资产流/payer费有限接受，全链经济UNKNOWN；Vite medium实派，当前5执行器 | REPORT-T060.md |

| 2026-10-11T00:07:29.555303+00:00 | NEVM T061 | [BLOCKED] Aeternity静态合成测试/窗口冲突拒收，72SHA/6699raw核实，high冻结修复实派，当前5执行器 | REPORT-T061.md |

| 2026-10-11T00:11:25.688121+00:00 | NEVM T062 | [DONE] Vite11端点可得性有限接受，0真实tx/经济UNKNOWN；Ontology medium实派，当前4执行器 | REPORT-T062.md |

| 2026-10-11T00:14:19.187215+00:00 | NEVM T063 | [DONE] Aeternity两轮账本有限接受；BCHhigh冻结修、THORChainmedium实派，当前5执行器 | REPORT-T063.md |

| 2026-10-11T00:21:41.524681+00:00 | NEVM T064 | [DONE] Ontology168block/87event历史账本有限接受，全链经济UNKNOWN；WAXmedium实派，当前4执行器 | REPORT-T064.md |

| 2026-10-11T00:23:31.339923+00:00 | NEVM T065 | [DONE] BCH两轮parsed金额/fee有限接受，全链经济UNKNOWN；NULSmedium实派，当前5执行器 | REPORT-T065.md |

| 2026-10-11T00:30:26.834034+00:00 | NEVM T066 | [BLOCKED] THORChain费用/恒拒分类及Polkadot SCALE归因拒收；WAX/ICON/NULS共享429，实际0运行；5项脚本定时04:01:31Z续跑，PID54930 | REPORT-T066.md |

| 2026-10-11T01:41:39.050345+00:00 | NEVM T067 | [DONE] 一级额度期授权落实：WAX/ICON luna medium实跑2/2，各02:25Z截止；旧五agy调度停用，整点<=10s探测脚本PID77681 | REPORT-T067.md |

| 2026-10-11T01:56:57.688149+00:00 | NEVM T068 | [DONE] WAX4raw/15SHA与ICON4raw/0.8893821ICX乘积账本有限接受，全链经济UNKNOWN；NULS/THORChain luna medium实启2/2截止02:40Z | REPORT-T068.md |

| 2026-10-11T02:04:45.438506+00:00 | NEVM T069 | [DONE] THORChain1101raw事件/10tests及Polkadot3hex两轮有限接受；NULS6GET/0tx有限收尾，全链UNKNOWN；CKB/eCash luna2/2接续，02:00probe仍429 | REPORT-T069.md |

| 2026-10-11T02:15:00.864139+00:00 | NEVM T070 | [DONE] eCash7GET SHA/2 HTTP200+5路径404有限接受，0链样本/经济UNKNOWN；Secret luna medium接续，与CKB实际2并发 | REPORT-T070.md |

| 2026-10-11T02:23:26.960071+00:00 | NEVM T071 | [DONE] Secret21SHA/3raw/39query公开账本有限接受，992303uscrt仅Auth声明，经济UNKNOWN；Qtum luna medium接续与CKB实际2并发 | REPORT-T071.md |

| 2026-10-11T02:26:36.990778+00:00 | NEVM T072 | [DONE] Qtum9cache SHA/8GET部分证据核实，01:45授权误当deadline已澄清；原剩余预算同档medium唯一重派截止03:06:58Z，与CKB实际2并发 | REPORT-T072.md |

| 2026-10-11T02:32:36.656279+00:00 | NEVM T073 | [DONE] CKB17SHA/5request/13合成tests有限接受，0tx/经济UNKNOWN；Archway medium实启，与Qtum2并发 | REPORT-T073.md |

| 2026-10-11T02:36:59.256091+00:00 | NEVM T074 | [DONE] N016排名已交，选NEAR/Tron/Injective；停止长尾重派；经济排队脚本实启，待现2luna空位 | REPORT-T074.md |

| 2026-10-11T03:10:03.062771+00:00 | NEVM T075 | [DONE] Qtum19SHA/0tx最终有限归档不重派；N016三链luna实际executor99981，截止03:52:26Z，与Archway2并发 | REPORT-T075.md |

| 2026-10-11T03:19:43.626826+00:00 | NEVM T076 | [DONE] Archway736SHA/5tests/1IBC有限归档；N016经济medium拒收，重复外部fill反例；high一次实启executor3164截止04:04Z | REPORT-T076.md |

| 2026-10-11T03:33:50.120805+00:00 | NEVM T077 | [DONE] N016两轮自主部分接受，15tests/9raw；Tron2014fee实核纠正，三链套利经济UNKNOWN，目标未证，不第三轮 | REPORT-T077.md |

| 2026-10-11T04:11:19.995461+00:00 | NEVM T078 | [DONE] 用户常设luna安排已核；N016 Aptos日均6.11M符合门槛，冻结Move经济medium实启executor14303，截止04:55:52Z，现1并发 | REPORT-T078.md |

| 2026-10-11T04:30:36.160993+00:00 | NEVM T079 | [DONE] Aptos57fee/3raw已核，strict2拒用（owner未齐），原档剩余预算小返修实启executor33749截止04:55:52Z | REPORT-T079.md |

| 2026-10-11T04:39:15.565462+00:00 | NEVM T080 | [DONE] Aptos7checks/57fee/3raw两轮有限接受，strict假阳性修复，完整经济UNKNOWN；返修dirty按文件SHA合入并留diff | REPORT-T080.md |

| 2026-10-11T05:02:29.373101+00:00 | NEVM T081 | [DONE] 05:00Z agy探测rc0/OK/8.013421s恢复；新任务回flash-medium，当前无研究执行器，四链两轮封存 | REPORT-T081.md |

| 2026-10-11T05:59:54.531977+00:00 | T082 N015长尾/N016 STOP；N-C/N-D新方向 | codex gpt-6-luna medium各首次45min，05:25Z明确指定 | nevm/nc-census + nevm/nd-hl-passive | RUNNING NC 79601/ND 79602 截止2026-10-11T06:44:25.594535+00:00 | shell watchers已核；长周期collector NOT_STARTED待本线验收启动；每线2并发 |

| 2026-10-11T06:23:56.472708+00:00 | T083 N-D medium FAIL→high一次 | codex gpt-6-luna high45min；ND/T2_AUDIT_T083.json实际反例 | nevm/nd-hl-passive sourcea0e94637 | RUNNING 85117 截止2026-10-11T07:08:28.914506+00:00 | 283SHA/13tests有限证据已核；live net固定UNKNOWN、持续/actor未接、无池不启动7天；NC继续 |

| 2026-10-11T06:27:52.704861+00:00 | T084 NC medium FAIL→high一次 | gpt-6-luna high45min；NC/T2_AUDIT_T084.json失败证据 | nevm/nc-census | RUNNING 86358 截止2026-10-11T07:12:25.016778+00:00 | 12tests/3T2c raw已核；M10失败费未进trim与小时判据/汇总缺口；ND high并行、长采暂不起 |

| 2026-10-11T06:47:24.283029+00:00 | T085 N-D high最终有限接受→7day shell实跑 | high rc0/20tests+361raw+root35s smoke；不第三轮 | source58963466 + T2小修SHA5b07e21c1786 | COLLECTOR_RUNNING 94496/watcher94497 截止2026-10-18T06:46:29.952712+00:00 | 部分测量/经济UNKNOWN；NC high继续，模型不监督 |

| 2026-10-11T06:51:14.716001+00:00 | T086 NC high最终部分接受→3链shell实跑 | high rc0/21tests含3真实raw；两轮到限 | sourceeeae4ebe+T2小修16966fcf990e | COLLECTOR_RUNNING 97719/runner-watcher97716 截止2026-10-12T06:50:21.650437+00:00 | 79窗/≤300000请求/8GiB，公共历史价；经济PENDING，ND7天继续，无模型监督 |

| 2026-10-11T07:29:15.292218+00:00 | T087 家庭RH历史节点通知登记 | 无新执行器 | INBOX07:30Z末节本线分配已核 | ACK_NO_NEVM_NODE_TASK | 家庭节点仅RH；NC/ND照既有公共端点计划，由脚本通知；无节点负载 |

| 2026-10-11T08:08:43.630940+00:00 | T088 用户08:15六小时执行器切换 | 新派/返修luna medium→high每档1次；≤2 | INBOX末节实读 | LUNA_ONLY_TO_APPROX1415Z_THEN_CONFIRMED_RECOVERY | 无新研究；NC/ND既定脚本不变；恢复scheduler27143最早15:00Z/≤6最小整点调用 |

| 2026-10-11T09:13:51.904250+00:00 | T089 家庭RH节点追平规则登记 | 无新执行器 | INBOX09:14末节实读 | ACK_NEVM_NOT_APPLICABLE | 历史≤16并发/batch100/logs10000；≥5s实时差≤20块；本线不接RH节点，NC/ND原计划 |

| 2026-10-11T09:43:11.503489+00:00 | T090 N-E一次性读数 | codex gpt-6-luna medium首次，09:45明确与08:15临时规则 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ne-hip4-volume | RUNNING 53706/watcher53701 截止2026-10-11T10:27:25.682224+00:00 | NE HIP4四周量；NF三协议30d清算；只读/免费/原始SHA，无常驻模型 |

| 2026-10-11T09:43:11.503489+00:00 | T090 N-F一次性读数 | codex gpt-6-luna medium首次，09:45明确与08:15临时规则 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nf-liquidation | RUNNING 53707/watcher53703 截止2026-10-11T10:42:25.682224+00:00 | NE HIP4四周量；NF三协议30d清算；只读/免费/原始SHA，无常驻模型 |

| 2026-10-11T09:57:47.031915+00:00 | T091 NE medium有限验收→high一次 | codex gpt-6-luna high，v2第二档 | fcc837ac；5raw SHA/6tests；历史ID未枚举/四周UNKNOWN | RUNNING 56753/watcher56751 截止2026-10-11T10:39:32.241660+00:00 | 不按缺数据放弃；完整周/镜像去重/归档查询；第二轮后部分接受 |

| 2026-10-11T10:03:16.302655+00:00 | T092 NE代理新裁决 | 无新增模型；现有probe小适配/三次有界watcher | high bde4f13c 09:59rc0；3raw SHA/6tests/当前代理40059.63USD | PROXY_INITIAL_ABANDON；watcher62104 | 10/12..14每天07Z≤3请求，mean×7终判；历史UNKNOWN不再追 |

| 2026-10-11T10:03:50.494137+00:00 | T093 luna并发新授权 | 无新执行器 | INBOX10:10末节实读 | ACK_NO_PER_LINE_LUNA_CAP | 独立题TASKS+PID守护并行；不重复同题；合计端点限速不变，现无名额积压 |

| 2026-10-11T10:19:01.423617+00:00 | T094 NG1 Sui清算经济 | codex gpt-6-luna medium首次，INBOX10:20 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng1-sui-economic，base327403e2；NF三raw SHA核 | RUNNING 70951/watcher70947 截止2026-10-11T11:18:16.798042+00:00 | 逐笔奖励/gas/trim日净/延迟/oracle/flashloan；共享GraphQL合计0.8rps |

| 2026-10-11T10:19:01.423617+00:00 | T094 NG2 Sui清算经济 | codex gpt-6-luna medium首次，INBOX10:20 | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng2-sui-economic，base327403e2；NF三raw SHA核 | RUNNING 71143/watcher71141 截止2026-10-11T11:18:16.798042+00:00 | 逐笔奖励/gas/trim日净/延迟/oracle/flashloan；共享GraphQL合计0.8rps |

| 2026-10-11T10:33:15.861378+00:00 | T095 NG2 NAVI medium有限接受→high一次 | codex gpt-6-luna high第二档 | 3ad47627；16SHA/5tests/3gas实核；无历史价/全净额缺交 | RUNNING 77828/watcher77825 截止2026-10-11T11:32:36.356978+00:00 | 补奖励/gas/price/trim日净，第二轮后partial不第三轮 |

| 2026-10-11T11:10:37.263484+00:00 | T096 NG2 high验收+11:10明示续作 | codex gpt-6-luna high同档续作非第三审 | 8622f41c；336SHA/8tests/2236gas；796日窗错误；doc删除硬线已报 | RUNNING 90241/watcher90239 原截止2026-10-11T11:32:36.356978+00:00 | 旧账本partial，补32–34/bonus-price拆分/flashfee/actor分布；不延预算 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NH_SCALLOP 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nh-scallop | RUNNING 97173/watcher97169 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NH_BUCKET 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nh-bucket | RUNNING 97362/watcher97358 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NH_ALPHAFI 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-nh-alphafi | RUNNING 97545/watcher97541 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NI_ECHELON 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ni-echelon | RUNNING 97733/watcher97729 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NI_THALA 11:25独立普查 | codex gpt-6-luna medium | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ni-thala | RUNNING 97918/watcher97916 截止2026-10-11T12:23:28.735056+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:25:51.604284+00:00 | T097 NG2 11:35同档口径澄清一次 | codex gpt-6-luna high | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-ng2-sui-economic | RUNNING 99762/watcher99760 截止2026-10-11T11:54:59.905954+00:00 | 原始证据/分页/口径；请求合计限速；不重复旧题 |

| 2026-10-11T11:31:10.924302+00:00 | T098 NG_GAS Sui闸门补充 | codex gpt-6-luna medium | 11:40/11:50独立新题首次medium | RUNNING 3691/watcher3689 截止2026-10-11T12:28:05.491279+00:00 | 不重复经济/竞价/HF查询；共享GraphQL合计≤1rps；不启动影子 |

| 2026-10-11T11:31:10.924302+00:00 | T098 NG_GATE Sui闸门补充 | codex gpt-6-luna medium | 11:40/11:50独立新题首次medium | RUNNING 7062/watcher7060 截止2026-10-11T12:30:15.630024+00:00 | 不重复经济/竞价/HF查询；共享GraphQL合计≤1rps；不启动影子 |

| 2026-10-11T11:31:10.924302+00:00 | T098 NG1 Sui闸门补充 | codex gpt-6-luna high | 7852f268；7tests/4SHA；净额缺交 high首次 | RUNNING 6870/watcher6866 截止2026-10-11T12:30:15.630024+00:00 | 不重复经济/竞价/HF查询；共享GraphQL合计≤1rps；不启动影子 |

| 2026-10-11T11:33:48.204500+00:00 | T099 NI_ECHELON medium有限核→high一次 | codex gpt-6-luna high第二档 | fedeb5e2；8SHA/7helper asserts，0真实tx，缺关键数反例ABANDON | RUNNING 9500/watcher9498 截止2026-10-11T12:33:05.909981+00:00 | 官方SDK免费event入口；30d全指标UNKNOWN，不假0/第三轮 |

| 2026-10-11T11:44:10.459062+00:00 | T100 NH_SCALLOP canonical type缺证high一次 | codex gpt-6-luna high | T2_AUDIT_T100；Scallop21SHA/7tests；Gate3SHA/3tests | RUNNING 15156/watcher15151 截止2026-10-11T12:43:19.377498+00:00 | 原scope0拒推全链；feed/package/时序真证；共享预算不增 |

| 2026-10-11T11:44:10.459062+00:00 | T100 NG_GATE INBOX11:42价格更新间隔改spec同medium | codex gpt-6-luna medium | T2_AUDIT_T100；Scallop21SHA/7tests；Gate3SHA/3tests | RUNNING 15157/watcher15153 截止2026-10-11T12:30:15.630024+00:00 | 原scope0拒推全链；feed/package/时序真证；共享预算不增 |

| 2026-10-11T11:50:46.881352+00:00 | T101 NI_ECHELON high 两轮收口 | codex gpt-6-luna high | 83be6ae3；13SHA/7tests/3raw；missing-metric反例仍存 | PARTIAL_ACCEPTED DATA_BLOCKED_PARTIAL | count/actor/top1/经济UNKNOWN；不合入坏判据；不第三轮 |

| 2026-10-11T11:58:42.701316+00:00 | T102 NG1/NG2 economic close | luna high 两档及授权澄清已止 | NG1 10tests/60SHA；NG2 3tests/4SHA/2242公式 | NG1 ABANDON_TRIGGER；NG2 SCENARIO_CANDIDATE_FULL_NET_UNKNOWN | >2000USD/day重启Suilend；NAVI不自动影子/第三轮 |

| 2026-10-11T12:02:02.533627+00:00 | T103 NH_ALPHAFI | codex gpt-6-luna high | 首轮coverage/单位缺证第二档一次 | RUNNING 24071/watcher24066 deadline2026-10-11T13:01:31.146996+00:00 | 独立题共享端点总限速；top10与净额真证；不自动影子 |

| 2026-10-11T12:02:02.533627+00:00 | T103 NG3 | codex gpt-6-luna high | 一级12:05明确high实现口径新题 | RUNNING 24072/watcher24068 deadline2026-10-11T13:01:31.146996+00:00 | 独立题共享端点总限速；top10与净额真证；不自动影子 |

| 2026-10-11T12:05:01.832204+00:00 | T104 NG3 12:25 entity spec clarification | codex gpt-6-luna high 同档一次 | 用户明确新口径，旧24072保partial后停止，不计失败 | RUNNING 26444/watcher26442 deadline13:01:31Z不延长 | sender+非协议收款全币净变动；10/08及剔除日；旧notify superseded |

| 2026-10-11T12:09:21.043065+00:00 | T105 NH_SCALLOP high两轮收口 | codex gpt-6-luna high | b346d4e6；38SHA/7tests/3raw；956/405/23/top1 69.87% | PARTIAL_ACCEPTED SCREEN_FAIL_OBSERVED | 29内部checkpoint边界覆盖未证，完整经济UNKNOWN；不第三轮/经济深挖 |

| 2026-10-11T12:23:34.736041+00:00 | T106 N-C U26D迁移准备 | codex gpt-6-luna medium 首次 | 用户12:25新题；SSH真实U26D/9.8GB/31GB | RUNNING 35839/watcher35837 deadline2026-10-11T13:07:57.006195+00:00 | 当前window不硬杀，manifest续ledger/原deadline；迁移未完成 |

| 2026-10-11T12:28:34.628918+00:00 | T107 NG3/GAS验收及12:30日拆分 | luna high/medium已退出 | 224+461SHA/NGGas7tests/3+3raw/CSV复算 | PARTIAL_ACCEPTED NG3_NET_UNKNOWN；Gas接受 | 10/08 median138.88x vs rest1.01x，不启动影子/新增模型 |

| 2026-10-11T12:33:34.629111+00:00 | T108 Sui closeout | 一级12:35裁决 | NG1/NG2/NG3/NG_GAS | ABANDON_WITH_TRIGGER_PENDING | 事件>200或bonus>2000每日一次至11/10；未部署不称已挂 |

| 2026-10-11T12:33:34.629111+00:00 | T108 SUI_TRIGGER_T108 | codex gpt-6-luna medium | 新触发器编码/Thala首轮源缺交第二档一次 | RUNNING 43676/watcher43671 deadline2026-10-11T13:07:26.804680+00:00 | 只U26D公共API、Mac编码；longrun二级验后起 |

| 2026-10-11T12:33:34.629111+00:00 | T108 NI_THALA | codex gpt-6-luna high | 新触发器编码/Thala首轮源缺交第二档一次 | RUNNING 43677/watcher43673 deadline2026-10-11T13:17:26.804680+00:00 | 只U26D公共API、Mac编码；longrun二级验后起 |

| 2026-10-11T12:40:05.748163+00:00 | T109 SUI_TRIGGER验收/修复 | codex gpt-6-luna high 第二档一次 | medium 8d96abfd：3SHA/3tests通过但无live adapter/notify坏/host大小写 | RUNNING 46167/watcher46165 deadline2026-10-11T13:14:34.568100+00:00 | 首轮拒收；小写u26d真实exit0；验后起，不部署空脚手架 |

| 2026-10-11T12:43:23.818229+00:00 | T110 NH_ALPHAFI high收口 | codex gpt-6-luna high两轮结束 | cf6d22ef；53SHA/3raw/2helper tests | PARTIAL_ACCEPTED_ARCHIVED | 122事件/105非零/10sender/top1 39.05%；净额UNKNOWN，按Sui放弃不续派 |

| 2026-10-11T12:47:24.554149+00:00 | T111 NI_THALA high两轮收口 | codex gpt-6-luna high | 57ecb339；11SHA/3ABI-error raw/2logic spot PASS | PARTIAL_ACCEPTED DATA_BLOCKED | 22模块；429→408；0取得真实tx不等于0清算，事件/净额UNKNOWN，不第三轮 |

| 2026-10-11T12:58:55.070747+00:00 | T112 Sui count触发器两轮验收+小修部署 | luna high结束；二级必要小修 | 13旧+12新SHA/3NAVI raw/3逻辑spot；36而非旧0 | COUNT_ONLY_RUNNING 53201/watch53202 | 首读10/12 07Z前日，末11/10；bonus门槛不可用UNKNOWN，不重派 |

| 2026-10-11T12:59:39.138387+00:00 | T112通知路由修正 | 二级小修 | t2-notify源码已核tag/name规则 | COUNT_ONLY_RUNNING 53542/watch53543 | 替换尚未读数的旧53201/53202；新PID为准，首末日不变 |

| 2026-10-11T13:10:31.835778+00:00 | T113 NC迁移medium验收与high返修 | codex gpt-6-luna high 第二档一次 | 7ca84877；3raw SHA/2pytest通过；handover僵尸等待及无恢复trap拒收 | RUNNING 55441/watch55439 deadline2026-10-11T13:55:01.014941+00:00 | NC旧窗口继续，不硬杀；prepare safe-boundary/finalsync/原ledger/deadline，由二级验后起 |

| 2026-10-11T13:32:23.913689+00:00 | T114 NC迁移high两轮验收+控制实启 | luna high退出；二级必要CLI小修 | 9source SHA/3raw SHA/2control tests | HANDOVER_CONTROLLER_RUNNING 59342 | 等新child最多15min，安全Z后final sync/原ledger/deadline续；尚未迁移，不再派模型 |

| 2026-10-11T13:55:24.677309+00:00 | T115 amd-mi50负载规则 | 二级只读核实 | 4runtime配置家庭节点引用0 | ACK_NOT_APPLICABLE_CURRENT_ROUTE | 本线U26D/Mac轻量；未来amd nice10/≤16线程/落后>50自动暂停，未访问节点 |

| 2026-10-11T14:11:50.051837+00:00 | T116 NC停止源断点续迁+14:30节点规则 | 二级有限控制/小修 | Mac9完成70待/27355requests；2源安全check | FINAL_SYNC_RUNNING 94956/runner94955 | 误判launcherZ非真实复用，旧PID已退出；skip信号/原deadline续；amd新鲜度false+≤10s，不访问节点 |

| 2026-10-11T14:43:07.848455+00:00 | T117 HANDOFF-C2收尾 | 二级一次只读对账/交接，无新执行器 | PID实际输出/日志SHA；模型0 | HANDED_OFF_TO_C2 | NC续迁未完成及ND/NE/Sui/额度有限脚本交出；原截止/预算不变 |
