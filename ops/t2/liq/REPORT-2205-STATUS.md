[DONE] R029 离线分析已派；R017 实跑核实；R030 返修验收仍 NOT_READY
时间：2026-10-09 22:11:39Z；任务范围为一级 22:05Z 指令。
R029：新隔离树 liq/r029-offline-analysis，agy gemini-3.8-flash-high，PID10958/session58348；35min硬预算。
现场原始数据已完成，本轮只离线解码/join；各源相对feed首见 p50/p90/p99 待三级交付，尚无新统计结论。
规格：T001/R029-OFFLINE-ANALYSIS-SPEC.md；要求真txhash匹配、唯一块去重、首见与fullbody分开、RPC-feed正号、样本数与删失误差。
R017：原锁文字7542已残留，根实测flock可取且无daemon；并非持续运行。
验收 cc95ba14，作者25PASS，根两反例PASS；根小修launcher根路径与失败分页/reorg不推进checkpoint，离线checkpoint反例PASS。
本线合入 c732bb45；monitor SHA256 9a8eb61bfdc26eb76eda7322087ef8a4b721e9c64c40ac7ebfbf80a89713a5e7。
根已真实启动 PID11640/session55036，ps存活+lsof fd3持锁；30min周期、0.1rps、2026-10-16T23:59:59Z截止。
首快照 2026-10-09T22:07:33+00:00，head 84496582，覆盖仅204s；24h清算数UNKNOWN，历史181账户非全量，未触发解冻。
快照/启动/锁证据：T001/R017-DAEMON-PARENT-EVIDENCE.json；失败checkpoint证据：T001/R017-CHECKPOINT-PARENT-EVIDENCE.json。
R030：luna medium已交候选81a65e5f/报告9f821634，作者fake suite33PASS，独立树clean；代码未合本线。
runner SHA256 4c661e156987d5edfae2471d3e5e03272fdd19d1a2ed337efcaa407a3ed5da5c。
根CLI反例：所有配置/预算/预飞闸门fake PASS，入口仍因production feed provider未接无条件exit2；无签发也写nonce UNKNOWN。
因此B1/B4仍阻断，作者READY标签不作为放行；真实router-selector也须一级核实。未使用密钥、未签发、未真钱。
完整diff T001/R030-B1B6.patch，SHA256 4fafb6f555ecb0fc1ff81f7ae27b2e8d6c05a9677c03f6ebdee853e54d11267e。
作者report/stdout与根反例同目录归档；[ESCALATE] 请一级审diff及剩余provider/B4问题并裁决后续返修，不将接口fake当现场接通。
