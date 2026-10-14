[ESCALATE] T059 c2-liq：真实Route01采样已验、计费与LC R2部分收口；agy传输断线按协议回退（2026-10-14T12:14:08.215844+00:00）

1. T058 cf7ea206 后收到实际完成，状态以本报取代T058/HANDOFF在跑快照；未签发、未增加feed、未部署或改生产进程。
2. 真实采样a65474ad / PID17536 wrapper退出0，而RPC退出2是first-error停，不是全闸PASS。二级核10对原request/response与冻包逐字及SHA/id一致，HTTP200，累计4688B、10/12请求、无11/12原件；同步false/head88344915，历史target83350115≤head−100。
3. 实际原header块83350115/hex0x4f7d263/hash0x767c524efb6943ddd61b4be4217316c3843a7ca44df66551c2e98ab8a3728deb。作者report括号0x4f7ce43写错，根验以原header为准。post-parent未做，不能认两次一致。
4. 992008四ABI词21722/0/30542000/0，乘积663433324000原生wei（0.000000663433324 ETH）。只是未绑定NodeInterface估计，不是路线总gas/已付费/eligible；不把L1子集再次加费，不美元换算。
5. 992007 result0x只证明无RPC error，不单独证明override执行；992009原BadAmount0x749b5939匹配；992010原Panic0x11≠ProfitFloor0xf0a41e3e，collector即停，余2配额不得继续/重试/刷新。对经济意义/因果执行PC仍UNKNOWN。
6. 根验新原件：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/capture-root-accept-20261014T120001Z/verification.json，捕获manifest SHA7a6685604eaa2a0d744cde5e46ee9eb5ddc63c7d6cc472dd56277528a7e3f372；root6 mocktests PASS/0.013s exit0。原actual-source479364d9/tests9651beb7与source_manifest一致。
7. 原helper真实读数据保留，但工具闸未全过：read()无界后cap、秒UTC未存start mono导致实测1.05s间隔不可核、eth_syncing原代码不拒初始resync。此次实际4688B/false已核，不扩大为工具通用PASS；UNKNOWN写明，离线R2已派。
8. 计费R2 commits298d83f5/27beaaa9 root16PASS/0.010s exit0；消费源ceb512a7/table9a353f10/tests7f747d1a同原报告SHA。二级改992007.params重算SHA后已UNKNOWN，不再FEE_EVIDENCE_BOUND；floor纯规则已恢复≥3fee/gross覆盖floor/net>0，Route03单位改ETH不测量。
9. 计费R2部分接受、两轮冻结：仍错误要求dummy eth_getCode返回runtime，而未部署dummy原件应0x；二级counter原件fee-r2-root-counter.json证实此额外闸。捕获schema/完整四witness/post-parent/真实calibrated保护仍未齐，实际/日净UNKNOWN。不能把16PASS当完整消费/生产放行，不第三轮同consumer。
10. LC R2 commit30b35766 root20PASS/0.08s exit0，源码5d715b85/tests e21b51ae同作者原SHA；JSON403/401与持久ban/重新载入拒绝例通过，state machine离线模块接受。生产接线UNKNOWN，不部署。
11. 作者LC生产路径有误：本线实际生产快照为official_hourly_disk_v3.py b24cbfc3/r046_runtime4a7f70f0/feed_conn_guard_nodel bc641965，ledger ~/.feed_conn_ledger.json与liq-feed.lock；不是虚构 ~/.c2liq/feed_guard_ledger.json，不按旧report路径上线。
12. 新范围LC-ACTUAL-RUNTIME-GUARD-ADAPTER-R1只做真实runtime离线adapter/fake transport/旧ledger兼容，默认agy medium PID47509；12:09:32 SSL EOF/grpc2退出3，零diff/报告，不凭退出接受。
13. B8-R01-CAPTURE-READSAFE-R2 agy high39691在12:08:26 503UNAVAILABLE/invalidstream/grpc2退出3，同样零diff/产物（基准仍a65474ad），不是质量第三轮。
14. 同线1h M4 11:34:32 Remote closed/grpc2 +上述两次均有原log，满足PROTOCOL用户13:52'本线1h断线≥2直接codex luna high'。已记'agy断线回退'，无需等一级裁决；默认非资金AGY规则继续适用下一普通新任务。
15. 当前实核在跑2个codex luna high：READSAFE-R2-FALLBACK52554/launcher52551/guards52555/52556，截止12:29:37Z；LC-RUNTIME-R1-FALLBACK52757/launcher52756/guards52758/52759，截止12:29:38Z。agy=0；总2≤4、无下限。全路径/实际安全字段见/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/agy-disconnect-fallback-20261014T121135Z/root-safe-count.json，items.json及新spec。
16. 两单均原范围零RPC/SSH/feed/服务动作，只读helper/tests/离线Panic假设或runtime兼容；不使用剩余取数额度、不改资金代码/冻包。后续收到完成先核diff/禁止删除/源SHA/原测试/实际产物再定。
17. L-B与M4范围边界沿用T058：28seq前缀差、合计读取预算超限不认PASS；M4 expected_res复制不是真实quote/<8ms。A/B economic_executable UNKNOWN，不额外投入。节点10/15 12Z无数据时一级按用户决定提议关，二级不关停。
