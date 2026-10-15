[ESCALATE] T238作者交付仅部分验收；交一级安排第二轮独审
- 作者25097自然exit0，候选OUT：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t045-f1f2f5-luna-20261015T181400Z/evidence-20261015T181400Z。
- 根核309/309 manifest SHA与大小全同；manifest6462c8078f7eb1c8b2af2d297ffbbf85d31cebe18458bbbc431ab4730fa40788。
- early_smoke639e8a69a88d790d60d3bbf64c33fb50f9e24afb8e0b5c235b24c3c98ac5cbef；native_weiec0864d7da9932dd7d02539259daafbc45b7ac4acac647e133732894021fb0b2。
- native_ledger_rebuild.py仍8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8，F3未动。三文件AST禁删调用0。
- 抽看真实diff：入口改lazy proof；F2两处恢复精确==；新增最终head/account/费用帽复核。不是独立审查结论。
- 原stderr/exit核112tests OK/exit0，CE01–20在内；CE21与资格合成类13项未跑，不能称全套通过。
- 真CLI只跑缺qualification负例，exit2、RPC0，未进入F1正向分支；作者报告正确BLOCKED。正向入口须修后资格，不能用mock身份冒充独审。
- ROOT-T241-T045-AUTHOR-PARTIAL-20261015T183400Z.json已落；已通知一级依18:12裁派第二轮审，本线不重复派审、不指令t2。
