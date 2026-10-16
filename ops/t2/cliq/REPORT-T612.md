[ESCALATE] T612 影子运行事实登记；T598首审REJECT保留、T607同会话补核在途

证据：ops/c2/liq/t612-shadow-running-and-first-audit-intake-20261016T211209Z
T1K21:10Z实核：新3520299/start44589657/run210926，旧已退/Base在/9642与8548各1。
60s RSS115.27MiB，初始全窗OLS22.31触发800MiB锁存；无stop/submit0。
hour rollup未到3600s=UNKNOWN；前904条无WOULD_SEND，C1字节/首10min仍待，不冒PASS。
本级未另SSH/采集/启停/改参数。
T5986311已21:10:31Z自然exit0，原首审verdict REJECT；143tests0为审者原件声明，本级未全套复跑。
三原finding：顶层settled覆写rollback、正式CLI无extension genesis调用、FileSigner未显式zeroization；均保留原文，未替一级裁适用范围/资金影响。
四生产可达性/RPC语义/journal/V2层次补核同审者UUID已实际28371运行，需收T607后汇总，不以首稿漏审冒最终全链结论。
T611同作者27803继续只离线修chain/两硬帽，未获执行许可。
