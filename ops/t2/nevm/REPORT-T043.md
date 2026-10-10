[DONE] N015 Flow/Tezos高档部分验收，Kadena/Vaulta接续

- T042通知为自身回流；本报告处理已实际退出Flow/Tezos high，不重复派Stacks。
- Flow源bd20daaaca703572a92211f30c0f9846d1f5a07e；Tezos源479e5531b32ee1bcac578f68f9c45bff28974dde，均rc0、子树自有提交干净。
- 实跑python3 tools/onchain_research/n015_flow_test.py：11 tests OK exit0；n015_tezos_synthetic_test.py：7断言PASS exit0。
- Flow三raw receipt/tx SHA、sender、status、gas与Transfer gross独立核实：out163701714/261976411/393088518raw，另一资产in5e21/8e21/12e21raw，非同A闭环。
- Flow检测仅V2/V3topic识别且统一dust1000，不能证所有协议/decimals；Cadence资源/native fee总体缺证，检测0不外推。
- Tezos三raw精确operation IDs/contract+tokenId gross核实A净4659/3102/2392raw，baker费10109/9308/7862mutez复算。
- Tezos gate仍由entrypoint/alias认DEX、不强制实际transfer成交；12strict/top1/完整窗口与同actor费用/日净USD不采。
- 按22:12Z常设规则二级自主部分接受三raw账本字段，其余UNKNOWN；不合通用检测器、不追加第三轮独立审。
- 两链classification低成本待命为研究建议。证据各HIGH/T2-RAW3-VERIFY.json、T2-VERIFY.log、T2_ACCEPTED_RESULT.json与SOURCE副本。
- Flow接受后接未触达Kadena Chainweb/Pact；Tezos接受后接Vaulta/EOS Antelope；不同执行账本/资源计费/池生态，用户广覆盖授权。
- 两者agy flash-medium首档45min，免key免费read，先官方当前协议/历史API可得性；独立nevm/n015-kadena、nevm/n015-vaulta及各wt。
- Kadena截止2026-10-10T22:58:55.651798+00:00；Vaulta截止2026-10-10T22:58:56.131300+00:00。
- 2026-10-10T22:14:29.987037+00:00 一次PID/ENDED核实5实际在跑：KADENA, VAULTA, STACKS, NEO, IOTA；T2-RUNNING-AFTER-T043.json。
- TASKS/N003/两链中文报告/状态板更新；脚本watcher守护，无模型监督与轮询。
