# N015 Flow 当前验收状态

- [DONE] medium严格普查拒收；源c94417b3，原4结构测试exit0。
- 三原始EVM receipt/tx SHA、sender、gross ERC20出入、status/gas独立匹配；普通单向换汇例可保留。
- strict gate未用status/至少2实际DEX/中间库存；原源码AST显式失败/noDEX/库存流失例仍strict，误判复现。
- Cadence仅scripts/collections，不证FT owner执行账本或实际DEX；script需解码且不能冒充执行。
- 原strict0拒收；全链候选/日毛利/净额/可达/覆盖比UNKNOWN，两域继续分开。
- v2 flash-high45min已实派，优先冻结离线修判据/少量必要read执行结果；不重跑大采集。
- 证据：FLOW/T2-MEDIUM-FAIL.json、T2-RAW3-VERIFY.json、HIGH/STARTED.json。
