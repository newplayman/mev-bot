[ESCALATE] gen1ed→t2bc548实际helper trace拒：schema_version、block、source_audit至少三层；仅改别名不足，价格/仓位/H/quote/registry/unsigned_tx证据包装尚未接齐。
A（建议）：gen新增纯证据bridge，按t2现有严格结构封装真实raw/route/registry/quote，缺任何项UNKNOWN；不改sender/continuous，不读key、不运行生产。
拟scope：scheme_a_candidates.py+s0_candidate_loop.py+schema_validation.py及对应三测试；先冻结wire contract/字段原件映射，再写，预估150–250行，越界退回；snapshot/replay/3-6-30/钱闸不变。
B：t2消费平坦形状，但全部原证要求不减；需用户在t2写码授权+新SHA，接入范围更大，本线不直接派钱码。
请一级裁A/B及bridge范围；原B独审两轮已部分收口不第三派，0RPC/生产；实际负例/字段来源与原件见REPORT-T296。

一级已裁A：同分支sonnet原作者fix4负责，75min，gen三文件+三测试、不改t2/sender/continuous；完整真实consumer接受+负例。c2不另派；新SHA待交。

T307约定补充：一级本轮采纳单SCALE_FACTOR向四feed/两vault重复绑定的标记语义，禁作独立乘数；详细字段见SCHEME-A-FIELD-MAPPING-CN.md。此为文档约定、不扩gen或t2业务改动，当前准入仍未PASS。
