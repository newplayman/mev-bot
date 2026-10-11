unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级codex gpt-6-luna medium；直接本地执行，禁止再委派/MCP/Gemini/agy/模型/子agent，父旧ROLE/T2_NAME不覆盖本轮身份。Codex额度错误立刻停止。
R045r：Vault AMM事件可见性及poolId分离，40min完全离线。R045常设做完下一项+04:10用户确认luna。理由：R045q覆盖coin-index稳定曲线，Vault同一emitter下不同bytes32 poolId及真实token边尚未检查；不能把vault地址当单池，不能预设RH部署Balancer。
硬线0网络/HTTP/RPC/SSH/feed/env/secret/key3/钱包/节点~/rh/真钱/交易/签名/生产/家庭路由，不download/install/delete/reset/forcepush/他人branch；只本题文件，tmp产物外置盘。不改I/L/M/N/O/P/Q或engine。R044F仍缺参数tape/同源证明，不在线。
输入固定P3双cache/registry，路径SHA见Qsummary/前题spec；全量已存receipt及getLogs，严格区分成功receipt/观察；现有ABI/source小范围检索，排除secrets/*.env/rpc_raw/target。无primary本地ABI就候选shape，不browse。
1 按本地primary ABI/source推运行时keccak事件签名/索引布局；本地目录tools/onchain_research/evm_arb_census.py的Swap(bytes32,address,address,uint256,uint256)只是signature string，不是官方部署证据。没有官方ABI只EVENT_SHAPE_ONLY/PRIMARY_UNKNOWN；如PoolBalanceChanged或其他vault事件无可信layout可仅topic形状观察，不能编动态数组decoder。
2 生产严格payload+hash/bn/bhash/txidx/logidx/removed/status/conflict身份；有失败、unknown、坏ABI均隔离，不凭txhash套成功。两缓存同identity矛盾显式排除。分拆topic总行/去重/成功receiptbacked/decodedshape/verified。
3 解出poolId、tokenIn/tokenOut、amountIn/Out raw（仅候选layout，不官方）；hash32 poolId不能推测池地址/weight/fee，主键至少(emitter,poolId)，同vault不同poolId须分开。不得仅vault碰撞当samepool路径。
4 同tx有可信shape时可记录ordered token edges/连续性，internalBalance/flashLoan/batchswap/netting缺state/trace不得当账户真实现金闭环。gas原生可receipt算，无decimals/价格/余额/完整Transfer/trace则利润/资本/可达性UNKNOWN，事件不等于套利。0目标只NO_OBSERVATION_IN_CACHE且DEGENERATE，非全链不存在；batch区间coverage仅观察。
5 真实production cache→artifact正例（至少3独立完整receipt；同vault两poolId不混、另一vault同poolId不混）及反例：topic collision/malformed/removed/failed/unknown/不同receipt身份/错getLogs payload/conflict/zero退化；断言实际CSV/JSON内容，不仅helper。运行时keccak已知值核对且记本地sourceSHA，无primary不冒充官方ABI。
6 raw3不足真实目标则全列并非目标普通Swap负例；tx/bn/bhash/idx/log/topics/data源绝对路径行SHA。完整双缓存production run与commandstdout，输入code/tests/source/outputSHA清单；结果可负，收益不可猜。
交tools/r045r_vault_amm_visibility.py、tests/test_r045r_vault_amm_visibility.py、ops/t2/liq/REPORT-R045r.md≤30、out/r045r/data summary/CSV/coverage/raw3/缺证表/SHA/真实stdout，git仅本题明确文件commit/status。到40mindeadline冻结exit由PIDguard通知二级，不新派任务/不notify一级。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根首验fd009006，4 passed(0.05s)，实际反例FAIL：同tx同bhash/bn/txidx/status但两份receipt.logs集合不相同（logIndex0 poolIdaa vs logIndex1 poolIdbb），现逻辑只比较四头字段而当2条receipt_backed SUCCESS/conflictedhash0。证据 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045r-root-review/conflict-counterexample/out/summary.json。
原medium原预算一次小返修，截止仍05:03:24Z，不升级。必须全receipt冲突隔离：同tx回执身份/完整logs集合内容/状态/gasUsed/effectiveGasPrice/from/to矛盾都不能借其中成功；不只是相同eventidentity变payload。不要污染I/Q等已有工具，仅R工具必要修。可用本地本题canonical receipt fingerprint；允许明确规范化合法重复但不吞坏logs/removed/未知状态冲突。
新增真实production cache→artifact fixture：上面的同头不同log集合0success、合法重复不膨胀、成功与unknown/failed冲突0success、跨receipt bn/bhash/idx的log不backed、错status/removed隔离。反例须非空输入并核CSV/JSON及计数，保留3独立成功分poolId fixture。
coverage用Psummary时需验证固定sourceSHA，显式缺证UNKNOWN，不能仅对任意旧JSON给数字。manifest补coverage源SHA（现在缺）。PoolBalanceChanged signature没有本地primary源只候选topic，不标来源在census（只Swap在census）；报告标清且不吹官方ABI。
真实双缓存全量重跑更新report/SHA，退出前commit明确本题files，不第三轮、不新任务。
