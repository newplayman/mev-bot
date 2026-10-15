# 方案C候选字段盘点 T221（0生产RPC）

15:22:47Z 从实盘机按指定路径只读提取；每JSONL最多尾262144字节和100条，非全量普查。原始采样输出与脚本留在 DATA/scheme-c-candidate-inventory-input-0aqxs44k，生产只读0写、RPC0、未读取密钥。

|数据|样本数|含block_hash|含market_id/borrower|可据此证明|
|---|---:|---:|---:|---|
|S0 candidates.jsonl|0（全文件0字节）|无样本|无样本|该路径当前没有候选，整体机会覆盖UNKNOWN|
|watchlist_cache|32|0|32|有quote/state block，但无日志hash/身份证据链|
|pricer_cache|92|0|92|78含quote/state block，14是UNKNOWN诊断；不等于可发候选|
|positions_liq|100|0|100|都有历史first_liq_block_B0，不能当当前新鲜B|
|morpho_events|100|100|0|有块/tx/log_index，但没有市场与borrower输出|

全部样本parse_errors=0；不能以样本比例推全量覆盖。实际sender-ready候选母集、无日志/oracle-only比例、可在3块内关联的比例均UNKNOWN，不填0%或100%。

生产S0源码SHA256 62757919038f31c5525fbafadc84616021e149a58933613b4f3ba3fa0673a258；只抽AST函数template_to_candidate，该函数复制template并以quote_block补signal_block，没有主动建立日志hash证据。主树版本不替代生产事实。

gen原b0_record没有hash，ev_row没有market/borrower。新增字段只对同块、同市场/borrower且来源可审计的日志建立候选证据；旧记录/无日志/来源或事件身份无法核实应显式UNKNOWN。不得用同块其它仓位日志或已完成Liquidate事件冒充全部可发送候选，更不能以旧B0改新鲜时间。研究cursor仍保留原处理语义。

适配边界：只改gen并不证明S0会传递新增字段。S0或其它输入适配若确需修改，须另列具体scope，未获批不得顺改；发送端对缺证据输入继续拒。schema与新gen SHA待实际交付/复核冻结。

当前动作：已派agy high离线gen实现，worker12433/独立守护12432；sender只写码授权草案已交一级审，未发给t2执行。未启动observer、无付费试跑、无钱包或S0改动。
