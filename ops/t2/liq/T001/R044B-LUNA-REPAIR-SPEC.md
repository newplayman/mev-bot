unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
同一codex luna medium原session一次返修，原16:04:35Z截止不变，不升级不新增失败。根复跑13tests通过、已有改善，但63e95964不能验READY。只改自己的wt-liq-r044-analysis-b-luna，不修改A，不能delete/unlink/rm；上次READY delete-add已恢复，但违反硬线，后续所有修改原位写入，保留审计记录。
先修小阻断并加真实E2E：
1 `python3 tools/r044_rpc_collector.py --help`实报ModuleNotFoundError:tools。交付直调和python -m均能正常启动，运行计划一致（不靠调用者手设PYTHONPATH）；CLI fake-server subprocess E2E必须实际跑。
2 真实census_watchlist_p3.json pools是DICT，值的字段pool/token0/token1/is_v4/hooks；collector迭代当前dict键直接送address并不正确处理V4/hook，analysisdict仅keys不给metadata。统一list/dict真实metadata loader供collector/analysis，读取实际归档fixture（只读），V4manager+poolId精确、已排hook记录。空universe/空addresses前立即BLOCKED，不发getLogs address=[]（会扫全链），无真实RPC调用。缺metadata保存UNKNOWN/OUT_OF_SCOPE而非伪净利。
3 perform_reverse_census在hooked仍in watchlist时例将净利1的候选判FALSE_NEGATIVE_IN_SCOPE，修为OUT_OF_SCOPE_HOOKED_V4先于in_universe，缺状态同理。上界仍不能因tax=STALE或statefalse赋正名义net：eligible false则上界UNKNOWN。
4 collector对receipt=None也输出coverage_complete=True，max_rolling_rps硬编码9（这是假测量：策略上限与实测必须分开）。请求rolling峰值真实计数、空null/log响应/缺block/hash/receipt失败对应partialmanifest；坏chunk/逆blockrange前拒绝。保存已取部分不删除旧文件；429/JSONquota仍锁存，不重试，不直接publicRPC。可按universe Swap tx hashes取receipts而非每块所有tx以控制免费预算，但覆盖边界必须可核，并据此reversecensus，不漏看范围内候选。
5 analysis只检查manifest有watchlist_sha而不验证相等、不验证from/to完整observedblock或N..N+3缺块，不能VALID。校验输入SHA与manifest、from/to/run frozen range、存在blocks/receipts可证窗口，未完整/不匹配BLOCKED/PENDING并显式UNKNOWN，不能通过用户传true强行完整。增加错误SHA/nullreceipt/empty-universe的subprocess fake E2E，原定方向/hex/缺metadata测试都继续过。
6 READY.timestamp_utc写15:55Z但你15:33:53就退出，这是虚假future timestamp。全metadata采用执行时实取UTC，禁止预先填时间；报告区分13test和新实际tests。禁止大段宣称全ready；netflow仍未实现及A serializer缺字段列未决。净资产Delta仍{},不要写UNKNOWN:0。若能在预算内从ERC20Transfer构造实际参与账户token现金流向量(Decimal/整数)、扣nativegas并有sameblockUSD依据再折美元；没flashloan/外部transfer/tax证据依然UNKNOWN，不虚报TP/precision。实测CPU/采集预算/429是A gate权威，不可静默换端点。
A需要的schema对齐notes：tri原生cycle{pools[3],tokens[4],zero_for_one[3]}已确认；两腿engine输出没有token/direction，缺字段必须保留UNKNOWN，不将全部UNKNOWN当统计已完成。本次先交可实际运行只读采集+failcloseddiagnosticpack，根不会称全指标就绪。
完成commit独立修复，更新READY/报告、给实际测试stdout/命令，禁止先写死结果。不连接真实RPC、不运行长采集、不启动常驻，退出PID守护自动通知根。
