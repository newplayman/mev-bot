unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你已是三级 codex gpt-6-luna medium，直接本地执行，不得再委派/MCP/Gemini/agy/子agent/其他模型；T2_NAME/旧ROLE是父历史身份，不覆盖本轮直接luna授权。额度错误即停。
R045l：四跳及以上真实交易路径的离线可观测覆盖，40min，依据用户20:40Z三跳四跳研究+R045常设下一项+01:45Z临时luna许可。与skim/Sync/JIT/backrun不同，查现成回执的方向性多跳路线，回答2腿/tri3以外是否有真实结构；不能把>=4 swaps当4hop套利。
安全：完全0网络/RPC/SSH/feed/钱包/私钥/secret/env/key3/真钱/交易/签名/节点~/rh/生产/家用路由器。不下载/安装/删除/reset/forcepush/改他人分支。只本树本题文件，tmp/cache/产物在外置盘。R044预算数据不动。
输入固定 analysis/fleet_revenue_20261004/rpc_cache.jsonl、fleet_tactics_20261004/rpc_cache.jsonl、fleet_revenue_20261004/tools/registry_compact.json，根路径 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis。复用 tools/r045i_settlement_analysis.py 严格receipt去重/冲突/ABI、已有V2/V3解码；允许只读同目录已存在脚本小片段，排除 secrets/*.env/rpc_raw/target。不读别的研究巨量全文。
1 固定来源SHA，全量成功receipt扫描。仅严格V2/V3 Swap事件、registry token0/token1 metadata方向映射；V2输入/输出双边歧义、signed V3方向错误、unknownpool、removed、failed、重复/冲突交易或log严格隔离。V4无可靠PoolId/token方向就UNKNOWN，不硬套V2。记录各scope分母/拒绝原因/观察块gap。
2 逐tx按真实logIndex排序还原有向token边。连续边 token_out == next token_in 且首尾同token、至少4边、至少4不同pool/中间无重复token才标 OBSERVED_SIMPLE_CYCLE_GE4；仍不是盈利证明。>=4Swap但分叉/重复/断开/无方向的单列 OTHER_MULTISWAP/UNKNOWN，不能任意排列挑环。重复路径/多循环要单列，并明确保守检出下界与无法分类数。
3 输出各2/3/4/5/6+边分布（按已证路径长度与rawSwap次数分别列，别混）；四跳候选unique tx/执行from,to来源KNOWN/UNKNOWN、pool/token序列、block/idx、gas原生wei（无effectiveGasPrice不得填0）、amount按token原始单位。识别执行地址同资产净Transfer/WETH不足或trace/prestate/valuation缺则经济UNKNOWN，不能把pool金额差当对手利润。可复用I Transfer解析，但不强制完整经济闭环。
4 检查候选路径是否全落在 formal watchlist 非hook池（只读外置 frozen watchlist config；路径若不明确先找FROZEN_SHA256清单，而不是读取全部RPC）。只标路径集合结构覆盖/2腿tri3长度限制；非同期数据不得说R044漏报。统计>=4路径与<=3区别以及观察执行者集中度，其样本来源限定缓存非全链，禁止日化/市场规模推断。
5 真实端到端fixture反例：4swap不闭合/分叉不可simple cycle；3hop不算4hop；四边闭合及方向正负；重复pool/token、failed/冲突/unknownpool/malformed/removed必须降级；gas缺失/跨币不能净利。实际 production run() + 输出断言，非常量测试。完整raw3候选，不足则全列并normal负例标明；hash/block/idx/log/topics/data+source行SHA。小样本n<3 DEGENERATE不入总判。
交付 tools/r045l_multihop_analysis.py、tests/test_r045l_multihop_analysis.py、ops/t2/liq/REPORT-R045l.md≤30行、out/r045l/data CSV/summary/coverage/source+artifactSHA/raw3、实际命令与测试stdout，git明确本题file commit/status。报告文字据变量，不预置正/负，没证经济UNKNOWN可交。绝对40min截止，完成退出PID守护通知根，不自己notify一级或新派任务。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

