[DONE] N015 Vaulta窗口外历史raw有限验收，Zilliqa接续

- T049为自身回流；只处理VAULTA HIGH/QUOTA_RESUME实际退出，rc0。
- 源c4e0bfadbb11f66d142dd79dd65a1a17de53b04c，自有树干净。
- 实跑python3 tools/onchain_research/n015_vaulta_assert_test.py exit0，57gzip SHA；业务断言主要读RESULT，二级另独立重算raw。
- 三gzip及解压bytes SHA、原始executed、授权actor swapdogedoge、canonical receiver==act.account转账独立核实。
- owner同A gross净core.vaulta::A 5/3raw、eosio.token::EOS 2raw（各4小数），仅token差额不含CPU/NET实际资源成本。
- 三block524713704/524703325/524703228，21:32:06/20:05:36.500/20:04:48；均不在窗口524717800..524725000。
- 三锚点不能计入抽样窗口/外推；原3strict/0.71%收益覆盖不采，raw HU/CHEX dust未预注册校准、完整pool与资源净额UNKNOWN。
- 交付CPU110683/NET7652 vs RESULT165199/7531不一致，两个总量均不采；免费RPC不能视为执行成本0。
- 按22:12Z常设规则二级自主部分接受历史raw授权/转账/资源字段；总体strict/日净/可达/成本覆盖UNKNOWN，低成本待命研究建议。
- 不合通用检测器、不追加第三轮独立审；证据T2-RAW3-VERIFY.json、T2-VERIFY.log、T2_ACCEPTED_RESULT.json与SOURCE归档。
- 验收后接未触达Zilliqa，先官方核当前升级后Scilla/EVM执行边界与实际免key历史API；用户广覆盖授权。
- agy flash-medium首档45min，独立wt-nevm-n015-zilliqa/nevm/n015-zilliqa，只读、有界冻结窗口，旧锚点与窗口分列。
- 实际executor PID33480，截止2026-10-11T00:01:43.133024+00:00，watcher已挂。
- 2026-10-10T23:17:16.661707+00:00 一次kill0/ENDED核实5实际在跑，T2-RUNNING-T050.json。
- TASKS/N003/中文报告/状态板同步，派后结束不模型监督或轮询，等watcher接验收。
