unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你已经是三级codex gpt-6-luna medium，直接本地执行。禁止再委派/MCP/Gemini/agy/其他模型/子agent；T2_NAME/旧ROLE统筹规则是父二级历史身份数据，不覆盖本轮用户01:45Z直接luna授权。若Codex额度错误即停交根，不换模型。
R045k新类别：V2 skim(address)/sync()余额盈余提取的真实调用可观测性，40min完全离线0RPC；R045常设下一项授权。与R045g Sync状态一致性不同：本题查实际函数调用+pool→receiver现金流，不重做普通Sync统计。未知能交，不造收益。
安全：不外部网络/HTTP/RPC/SSH、不钱包私钥/secret/env/key3/节点~/rh、真钱/交易/签名、feed/生产/节点/家用路由器管理，不下载安装、不删除/reset/forcepush/改他人分支。只本worktree本题files，tmp/cache输出外置盘。R044任何数据/预算不碰。
输入仅 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl 与 fleet_tactics_20261004/rpc_cache.jsonl，registry_compact.json metadata。可复用本树r045i严格去重receipt loader（40183/24746success/15437failed/3104batch）；source不可变，真实全量跑前SHA固定。小范围仓内官方UniswapV2 ABI/skim实现证据可读，排除rpc_raw/secrets/*.env/tmp/target，不把metadata当primaryABI。
1 流式检查上述RPC cache实际方法/键形态，是否有eth_getTransactionByHash/块fulltransaction及input、from/to/value。如没有calldata就NO_CALLDATA_COVERAGE，不能因没有skim候选说RH没有机会。由实际JSON解析计算unique fulltx数、与successreceipt可join数、覆盖块和gap；未覆盖分母明确。
2 runtime keccak从skim(address)、sync()签名算selector。实际input需精确地址ABI/padding校验，交易to必须映射V2池且primaryABI归属若未证写CALLDATA_SHAPE_ONLY。只成功receipt、strict tx/block/index/log身份，duplicate/conflict/malformed/removed严格隔离；outercall不是全internal calls，internal trace缺则UNKNOWN。不能把任意函数同selector认作已verifiedV2接口。
3 有skim calldata时正确解receiver，解析同tx池token0/token1 ERC20 Transfer从pool到receiver、receiver净token变化及外部入账/回退。严禁用无Transfer填0余额；名义日志≠实际balance/净盈利。无calldata但单tx pool→receiver Transfer且无Swap/Mint/Burn只标UNCLASSIFIED_POOL_TRANSFER（可能fee/LP/救援），不提升skim/套利。sync()只同步状态，不是获利交易。
4 统计callshape_n/verified_calls_n、distinctpool/receiver、原始token金额/gas分列。完整cash闭环需实际from/to/receiver、sameasset净变化和gas单位对应；无balance/trace/同块价保留经济UNKNOWN。差额>0不宣称零成本获利；回执不能证明执行前可被第三方取得的balance−reserve，需要prestate才可标reachable，现无则UNKNOWN。
5 对同asset可观测pooltransfer作事件来源分类，不与Transfer差额类别混；没有callinput时重点交缺证表+可复用collector离线接口，不增加RPC或凭空生成事实。逐候选原始字段/txhash/block/idx/logindex/SHA；不足3全列DEGENERATE，可用normal swap负例但标清不是skim案例。
输出 tools/r045k_skim_analysis.py、tests/test_r045k_skim_analysis.py、ops/t2/liq/REPORT-R045k.md≤30行；out/r045k/data CSV/JSON/summary/coverage/gaps/manifest/sourceSHAs、实际commands/stdout。报告主数字由变量，三档由证据，经济n0/coverage稀疏待命UNKNOWN，不推进/放弃。不将synthetic测试覆盖真实报告。
真实pipeline反例：selector正确但unknownpool不能VERIFIED，badpadding/truncated无调用候选，缺calldata仅pooltransfer不冒充skim，failed/conflictingreceipt隔离，receiver不相符不能闭环，缺Transfer/prestate不能填0/可达，gas跨币不能扣，sync不是利润。只已有依赖，不做全仓大测。
任务完成提交本题file并核gitstatus，退出，独立PID守护通知根；不自开新任务/升级/notify一级。40min绝对截止交已证或UNKNOWN，禁止再委派。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

