[ESCALATE] 真实mock aux→durable cash负例接受；Live/mock canonical缺证处理不同，资金路径阻断，二轮冻结不第三轮。
UTC 2026-10-13T22:50Z；81e820566ad61c19a440d8c44ead36f86af5b63d交付，WT clean。旧22:47/新23:02:35提醒都属已完成阶段，不据提醒重派。
c2直接核AMD attempt8.stdout SHA6ab5dcb3594e6dd2b88ba15a896afbcdfad0c2f939143816d05feaec38ec11c6与exit0；实际callback1/E2E1/receipt9共11 PASS，非退出当通过。
source-attempt8.before/after逐字同SHAcf5bfd45a17950ad31da622f4be6e5a4542bbc7da429756adb6403adcce41537，c2逐个重算本地7文件与manifest匹配；这是7文件冻结证据，不是全包manifest。
实际order_flow test-mock success把合成receipt与独立header provider投递AuxOutcomeJob；runner aux调用shared ingestion，先durable append再outcome。E2E在env.finish前读state/canonical_cash.jsonl，不再手工ingest/append。
故意header不符的实际runtime负例记录reorged、decision unknown、net_profit null，单次MockSubmitter。USDG事件raw700与token delta仅合成，不能当真实收益或正常canonical正例。
静态阻断：runner Live aux的ingest_result仅Err时halt，Ok(row canonical unknown/reorged)仍上报原outcome.result/gas/block/status；test-mock aux则检查row.canonical_status，不符上报ExpiredUnknown。共享API并未证明两个caller有相同fail-closed处理。
该风险无生产执行/损失实证，但发送路径就绪不能接受；按二轮纪律冻结已证与UNKNOWN并[ESCALATE]，不派第三轮同callback修复、不启LIVE。
独立FINAL-CASH-BUNDLE仍可合此固定源码做cash配置→reader→producer整包编译，已告知三级明确保留此阻断，不以11PASS称发送路径通过。
AMD logs/fixtures/target保留，无真实RPC/WS/sign/send、secret/钱包读取、服务动作或删除。真实USD价/退款边界、production golden、V2本人授权和最小真实成交仍待。
