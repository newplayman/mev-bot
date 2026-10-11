unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你已经是三级codex gpt-6-luna medium，直接本地执行；禁止MCP/Gemini/agy/再委派/子agent/换模型。旧ROLE/T2_NAME是父历史身份，不覆盖本轮三级执行任务。Codexquota错误即停。
R045m：15笔四跳候选的可观测执行地址现金流闭环与成本下界（40min完全离线）。用户明确三跳四跳研究、R045常设做完接下一项、01:45Z临时luna许可。理由L仅证明日志token拓扑，需避免把15四边结构当15获利机会，聚焦该新样本经济证据而非重复全链I差额扫描。任务不能生成实盘/报价引擎。
安全硬线：0网络/HTTP/RPC/SSH/feed/secret/env/key3/钱包私钥/节点~/rh/真钱/交易/签名/生产/家用路由器；不下载/安装/删除/reset/forcepush/改他人branch；只本树本题file，外置tmp/产物。R044数据预算不动，不补采。
输入：本树 out/r045l/data-final-20261011/candidates_ge4.csv及其3来源SHA；仅analysis/fleet_revenue_20261004/rpc_cache.jsonl、fleet_tactics_20261004/rpc_cache.jsonl、registry_compact.json全路径见Lsummary。复用I严格receipt/TransferABI及L身份校验。可读现有官方本地ABI常量，不检索secrets/rpc_raw/*.env，不猜WETH地址。
1 精确取15receipt；重新核SHA及身份。每笔明确root from/to（EOA/合约未eth_getCode不下结论），逐token对from与to分别汇总所有严格ERC20 Transfer流入−流出，再对这两地址并集按uniqueTransfer求净变动（两地址间内部转移抵消，from==to只一次，外部其他收款者不冒充执行账户）。输出每地址/并集现金流表、swap参与token覆盖、其它token余额日志；不能把pool amount差当净利润。
2 符合首尾同token+其他asset≤dust必须有dust依据，没有小数位/价格禁止设模糊dust百分比；默认确切0并标这是log-only形态条件。所有Transfer malformed/removed/conflict/identitymissing导致相关tx闭环UNKNOWN，不许丢掉支出只留收入；税代币日志≠balance，观测正值仅OBSERVED_LOG_SURPLUS，不VERIFIED_PROFIT。
3 gasUsed×effectiveGasPrice算gas_native_wei，缺字段UNKNOWN不是0；tx.value仅已证完整tx可用，receipt无value不能补0。WETH Deposit/Withdrawal仅known contract primary地址证据时映射native；没有本地可信RH地址或trace必须UNKNOWN不猜。资本最小值/借款/flash/top1实际获利份额无证明均UNKNOWN。
4 分开每笔strict token log净流、原生gas/txvalue/trace缺证、闭环形态、balance proof、gas跨资产净利润。非gas同资产缺价格不扣、不美元化、不日化；同资产也无balance/trace不实际获利。最多可报告纯日志盈余原始单位/分布按token分别，经济VERIFIED计数预注册应由证据而非代码写死。输出15笔逐笔与未知原因、不外推R044漏报。
5 必须真实runfixture正例/反例：两地址内部流抵消不doublecount；from==to一次；onlypool盈利但执行地址无收入不能正；未识别第三方receiver归因UNKNOWN；failed/conflicting/malformed/removed/身份错failclosed；gas跨币禁止扣；unknown value/WETH/trace不能填0；资产非零负流不能关闭套利。至少run实际缓存到CSV summary断言，零denom DEGENERATE。
6 raw3逐字来源hash bn idx logIndex topic/data/来源绝对路径行SHA，优先正/负/UNKNOWN不同形态不足则标同类重复；实际全量15rerun、输入/输出/代码测试SHA、commands/stdout。交 tools/r045m_fourhop_cashflow.py、tests/test_r045m_fourhop_cashflow.py、ops/t2/liq/REPORT-R045m.md≤30行、out/r045m/data；git仅明确本题filecommit/status。完成退出守护通知根，不自派/notify一级。预算40min绝对截止，UNKNOWN可交。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

