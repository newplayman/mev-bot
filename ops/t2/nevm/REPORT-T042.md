[DONE] N015 Hydration有限验收，Stacks未触达接续

- 按一级22:12Z常设规则自行部分接受，缺证记UNKNOWN；不另起第三轮独立审。
- Hydration luna源a3ff042740c24ce95d3a03e9d2c999e0f4d566c2，ENDED rc0，子树自有提交干净。
- 实跑 python3 -m unittest tools.onchain_research.test_n015_hydration_triage -v：6 tests OK、exit0；仅标准化离线判据测试。
- 二级独立复核decoded/nonempty/samples三缓存SHA，3extrinsic字节SHA、块hash/index与冻结raw一致。
- 三样本15643533-2、15643533-3、15643535-2的derived fee/tip字段与缓存一致；不当独立SCALE解码或真实费用包含小费证明。
- 仅合入冻结hex一致性和派生字段来源边界；strict三笔均UNKNOWN，不合通用检测器/采集器。
- runtime metadata/原始SCALE事件、owner完整资产账本、decimals、fee-tip包含关系缺证；全链strict/日净/可达UNKNOWN。
- 41非空块不能证明1508块完整覆盖；分类低成本待命为研究建议。
- 证据N015/HYDRATION/LUNA_MEDIUM/T2-RAW3-VERIFY.json、T2-VERIFY.log、T2_ACCEPTED_RESULT.json；原交付副本归档。
- 接续未触达Stacks：Clarity/STX/FT ledger执行模型，免key公共Hiro读端点；agy flash-medium首档45min。
- nevm/n015-stacks / wt-nevm-n015-stacks；实际executor PID16256；截止UTC 2026-10-10T22:55:23.790501+00:00。
- 2026-10-10T22:12:02.718148+00:00 一次kill0/ENDED核实Stacks/Neo/IOTA实际3运行；Flow/Tezos high已退出，进入下一验收批。
- TASKS/N003/中文报告/状态板同步；守护脚本通知，无模型监督或轮询。
