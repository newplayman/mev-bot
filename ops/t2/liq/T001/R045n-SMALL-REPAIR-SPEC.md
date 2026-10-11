unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级luna medium，直接本地修一次；禁止再委派/MCP/Gemini/agy/模型/子agent。原预算截止2026-10-11T03:34:47.529752Z不变，不加预算不升级。原spec0网络/RPC/SSH/key3/env/secret/钱包/节点/真钱/删除/reset/他人branch等硬线不变。
首验dc14460f根pytest4PASS(0.05s)，实际新增2皆singleV4事件。仍未合：parse_transfer错误被静默忽略，佐证Transfer无receipt完整identity检查；聚合delta只取known非hookV4子集，忽略同txunknown/hooked/wrongmanager等可能污染manager净流；没官方ABI/方向源码却能标严格观察cycle；raw3.csv1051三swap负例再度代替需抽的新增四边/未知样本。
一次最小修：
1 Transfer佐证全部严格身份txHash/bn/blockHash/idx与receipt；malformedTransfer、身份missing/conflict、removed、invalidlogIndex相关tx SIGN_EVIDENCE_INVALID，而不是skip收入支出；加实际run反例。unknownPoolId/hooked/未解V4/wrongmanager或同txmanager其他非Swap事件不能忽略后仍佐证当前known子集。保守最小singleV4且manager仅Swap事件可经验佐证，multipleV4一律AGGREGATE_NOT_PER_SWAP_PROOF降UNKNOWN除非primary语义已证。全txTransfer数量/manager net/source identities可审计。
2 官方ABI/PoolManager符号源码未找到就ABI_LAYOUT_LOCAL_ONLY、PRIMARY_SIGN_SEMANTICS_UNVERIFIED，不将经验Transfer符号提升成primary语义已证。已有15V2V3结构保留strict层；混合V4经验闭环单列EMPIRICALLY_CORROBORATED_CYCLE而非OBSERVED_SIMPLE_CYCLE_GE4严格层。若无官方证据可全部方向UNKNOWN，经济UNKNOWN照交。不得下载/browse补官方；只既有local授权数据。
3 原2新增严格阳性撤回/重分类为经验待核，小n2 DEGENERATE，不计已证新增。缺hooks/token字段必须UNKNOWN，不把空hooks当nonhook；manager PoolId键及严格ABI不变。固定cache/registry/watchlist来源SHA分析前核，失败停止不照写成功，只用authorized corpus。
4 新raw_review.csv必须包含2原新增四边经验/降级候选全部，再抽1真实DIRECTION_UNKNOWN四次以上tx。每笔hash/bn/idx所有swap+Transfer可审字段/topics/data/logIndex/source绝对路径行SHA/meta源。三swap负例不要当raw3新候选抽样。
5 加production run反例：bad/crosshash/missingTransfer、knownV4+unknownV4污染、singleV4 manager其他事件、twoV4 delta抵消不能每pool方向proven、缺hook未知、pinTamper停止，positive只能经验tag且strict新增0。保留原wrongmanager/hook/ABI等tests。真实全量跑新repair目录保留old，report≤30按新summary口径，input/output/code/testSHA及commands/stdout，commit/status只本题file。
6 对L完整590ID可复用L._run临时外置输出/生产循环计算对比；原L未存negativeIDs则不能假称无法核。此项若预算不够写NOT_TESTED，不要昂贵新统计。重跑证据够就结束，不能新类别/notify一级。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

