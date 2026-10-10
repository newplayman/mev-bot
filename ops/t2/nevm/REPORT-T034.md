[DONE] N015 Cosmos high拒收；v2 luna medium冻结数据接续

- 源f068fbd4965843b67c3c921916f24ff590fc9d4a，git status为空，执行器rc0。MultiversX消息为T033回流，不重复派。
- 实跑n015_verify_samples.py exit0，5个真实proof文件离线加载；二级独立重算3raw actor gross出入/fee/SHA。
- Osmosis例1 inner.sender A out7622884/in7635751净12867，两个中间token净0；MsgExec grantee与交易获益归属需分清。
- 例2 caller A out/in均5617029，caller A净0；contract留7925不能直接记caller毛利/签名者净利。
- Injective例3 transfer gross账本和fee重算见HIGH/T2-RAW3-VERIFY.json；native库存与费用尚未分清。
- 高档通用检测仍不可用：EventOrderCreated当成交、无A实际付出要求、多个正库存全被排除dust、native库存无条件豁免。
- 实际显式合成反例：未成交挂单事件2次+赠款A10，无A出/无实际DEX，检测仍is_arbitrage=True，已复现。
- 旧strict5、日化18066.4等不合入；全链严格/日毛利/日净额/可达/覆盖比UNKNOWN；保留raw账本证据。
- medium与high各失败1次，按用户v2实派codex gpt-6-luna medium一次45min；冻结缓存，不新增网络。
- 独立wt-nevm-n015-cosmos-luna/nevm/n015-cosmos-luna；runner7935/watcher7936；截止UTC 2026-10-10T22:29:12.594204+00:00。
- 2026-10-10T21:44:40.998529+00:00 一次kill0/ENDED核实 4 运行>=3，名单T2-RUNNING-AFTER-T034.json；模型实际STARTED记录已核。
- HIGH/T2-HIGH-FAIL.json登记失败证据；N003/TASKS/报告/状态板同步；不启动第三独立审或模型监督。
