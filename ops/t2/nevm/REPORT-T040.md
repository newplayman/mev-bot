[DONE] N015 Tezos medium拒收；high冻结修复已接续

- 源fc7a5dc8d5c2a601e0c7a817880d8c4cb3ecc19c；git status为空，runner rc0，产物存在。
- 独立三group原始SHA/owner、精确transactionId集合、token合约+tokenId账本与declaredfee重算PASS。
- 三例A转账raw净4659/3102/2392重现；不等于完整strict或USD净利，转账单位/来源在T2-RAW3-VERIFY.json。
- medium不可用：dust实际1e9raw，报告声称<=1；strict gate未使用操作applied状态。
- 实跑原源码AST gate显式合成failed状态/A100出110入/B库存损失999999999，仍strict=True，误判复现。
- symbol合并资产、min/max ID区间关联transfer、entrypoint/alias当actualDEX；群组多manager内容原子性/借还归属未证。
- USDt/kUSD等报价硬设1；窗口稳定币peg与完整同actor失败成本未证，不采USDnet/日化。
- 旧strict14/top1 92.86%/日净0.048048撤回，不合N003；全链候选/净额/可达/覆盖比UNKNOWN。
- v2 medium失败一次，实派agy gemini-3.8-flash-high一次45min，冻结优先精确identity/关联/dust/status/actualDEX修复。
- 不足证据允许raw-only+UNKNOWN有限交付；不重跑无限采集，三个真实排除/候选和显式测试要求已写SPEC。
- runner14370/watcher14371，模型/PID实核HIGH/STARTED.json；截止UTC 2026-10-10T22:49:21.625115+00:00。
- 2026-10-10T22:04:50.905550+00:00 一次kill0/ENDED核实4运行>=3，名单T2-RUNNING-AFTER-T040.json。
- 失败T2-MEDIUM-FAIL.json、三raw/命令证据保存；TASKS/N003/中文报告/状态板更新，无模型监督/轮询。
