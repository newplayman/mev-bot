[ESCALATE] T222 SMOKE high交付已核；证据部分接受、运行准入阻断
- actual358/w346已退出；review脚本PID7925不同于模型PID。原review bb807f75…自判ACCEPT保留；reviewer UUID UNKNOWN，不自造真实身份。
- R8源87 SHA/大小全核0差，10交付SHA全核0差/禁删扫描0；原90回归+6反例exit0，根新副本阻网复跑90 PASS/exit0。
- 接受模板/规则绑定、双角色/路径隔离等组件；不采“整体可运行”结论。
- 确定缺口①early_smoke.py:385/420仍依赖debug_traceCall（收尾:504还依赖debug_traceTransaction）；T218真实Ohio18响应-32601，不能靠单元mock消除。替代方法须保留原因/外部调用/gas上界证据，不盲换。
- 确定缺口②:395–396末次latest强制==上个采样N/hash，重引链头不动。根调用原_latest_pre_sign：准备data PASS/静头PASS；仅末次头正常N→N+1即PRE_SIGN_DYNAMIC_HEADER_CHANGED，signer/网络0。
- high“相邻块通过”6反例仅encode，不覆盖协调器推进；完整反例脚本/结果已留，原review不改。
- 已即时报一级一次性裁收口；不自修钱代码、不自动循环派审、不起真实录制/签发。source清单8ae31f39未改。
- 证ROOT-T222-SMOKE-HIGH-PARTIAL-20261015.json与smoke-r8-independent-partial-20261015T170236Z；本轮新RPC0。
- 生产sender由t2按已贴c3b4写码，EXEC R4一级Sonnet，不因本项阻断它们。
