[DONE] AVAX C017守护巡检正常；尚未采集完成
核验时间：2026-10-13T12:57:36Z；12:55:08Z采样。
- U26D launcher1747294、child1747339、guard1775179实际存活；Mac退出守护2825实际存活。
- 累计ledger44270/55000，起点40000未重置，剩余10730；本次只读SSH，无新增RPC。
- 活动rate_gate.json HTTP200、consecutive429403=0、pausedfalse；guard状态RUNNING。
- child --workers1、nice10、RSS206912KiB（约202MiB）；既验硬限制3GiB保持。
- 授权14h截止10/14 02:12:38Z，55k/第六连续429403/截止任何一项到达即停；不自动重启。
- resume.log仍在后续扫描阶段，不能从最后一行推断已完成；最终完整性/净额UNKNOWN。
- 原历史82.96%/506失败与S3冻结汇总保留；新进度不混入冻结经济结论。
- 现场证据：/home/u00/mev-research/nevm/t106_nc/avax_data/request_ledger.json、rate_gate.json、avax_resume_20261013T1200Z/GUARD_STATUS.json；exact ps。
