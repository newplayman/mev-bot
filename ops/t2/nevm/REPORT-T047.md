[DONE] N015 Stacks首档实现拒收，high冻结修复已派

- 恢复medium ENDED rc0源15c7156e73e4143be962a4264788c36cf24c1b33，自有工作树干净；不同于先前配额阻塞。
- 实跑python3 tools/onchain_research/n015_stacks_verifier.py exit0：17pages/209details SHA、3自测PASS；输出13 proven vs RESULT8。
- 唯一生产函数未实现>=2真实DEX检查；BOT->FRIEND100/FRIEND->BOT110无DEX赠款仍返回cycle，负例复现。
- 二级3raw SHA/sender/success/fee_rate/event12==cached12核实；vault STX净397171/102218/865594micro独立重算。
- 三签名者gross为空，sponsored=true、同sponsor SP000001F8X09FTYGS0BANJZ1842QQ0MH9XDSR；vault!=已证signer资产所有权。
- 原vault出回及bubo中间资产仅分主体账本线索；完整策略owner/实际DEX/beneficiary未证，费用不得默认扣signer。
- 拒收8strict/旧日净/设施价与归因，完整覆盖/定价/日净/可达UNKNOWN；不合通用检测器。
- 证据STACKS/QUOTA_RESUME/T2-MEDIUM-FAIL.json、T2-RAW3-VERIFY.json、T2-VERIFY.log及SOURCE副本。
- 首档实际实现失败按v2派agy flash-high一次45min，冻结输入、不新增网络；修生产gate/13vs8/events完整性/actor和sponsor归属，允许raw-only+UNKNOWN。
- nevm/n015-stacks原独立树；实际executor PID31168，截止2026-10-10T23:53:49.161313+00:00，watcher已挂。
- 2026-10-10T23:09:22.922559+00:00 一次PID/ENDED核实4实际运行；T2-RUNNING-T047.json。未新开其他链，因为本次为原任务修复，保持并发。
- TASKS/N003/中文报告/状态板同步；无第三轮独立审/模型监督，结束本轮等watcher。
