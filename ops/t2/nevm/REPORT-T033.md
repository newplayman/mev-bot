[DONE] N015 MultiversX medium拒收并按v2接续high

- 源83a364e6078df471f1d063b1cb2bb9ef628e9942；git status为空，执行器rc0。
- 实跑n015_multiversx_verify.py --self-test exit0；正例可翻转，但不证明owner/dust/实际DEX与SCR完整性。
- 独立3tx hash/sender/status/fee/shards/SHA及原始HTTP批次完整对象一致性PASS；费用687106840000000、407303230000000、429185000000000 attoEGLD。
- 显式合成反例：A out100/in110同时signer B out2000001，原验证器仍strict=True；receiver合约dust不能代替owner中间库存。
- collector dust含A利润，verifier排除A，两套判据不一致；main/results/log函数重复计数未证明2实际DEX。
- 背景100抽样仅生成随机索引，未取回交易；SC分页去重、SCR/跨shard执行完整性未经证明，旧0/921拒收。
- tip0无证据；全SC失败费用不是同套利actor失败账本；全链strict/日毛利/日净额/可达/覆盖比UNKNOWN。
- high只试1次，45min优先离线冻结数据修判据/覆盖；字段不足允许raw-only+UNKNOWN有限交付。
- 实派agy gemini-3.8-flash-high；runner7091/watcher7092；截止UTC 2026-10-10T22:27:08.439581+00:00；模型/PID见HIGH/STARTED.json。
- 2026-10-10T21:42:35.112952+00:00 一次kill0/ENDED核实 4 运行>=3；名单T2-RUNNING-AFTER-T033.json。
- 失败证据MULTIVERSX/T2-MEDIUM-FAIL.json；三raw证据T2-RAW3-VERIFY.json；N003/报告/状态板已更新。
- 不合未证普查代码/旧数字，不启动监督模型或轮询，继续由watcher通知后验收。
