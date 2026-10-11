unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级luna medium自己直接修，禁止再委派/MCP/Gemini/agy/其他模型/子agent。原预算一次小修绝对截止2026-10-11T04:15:12.823325Z不变，不加预算不升级。原spec0网络/RPC/SSH/key3/env/secret/钱包/节点/真钱/删除/reset/他人branch等全部硬线不变。
根首验838748b3/f5da4a34 pytest5PASS0.04s，但events仅按tx hash/bn/idx/logindex建key，没有log对receipt blockhash/字段匹配；getLogs任意tx同hash就套receipt状态。firstswap=next(after)按cache插入而非position排序；可能failed swap被选首次、window_transactions/direction统计混failed/getLogs观察；completeblock仅loader标签无序列/冲突校验。V2 Sync是首次可观察储备snapshot不是Initialize。
一次最小修：
1 receipt日志先strict sanitizer所有logIndex/conflicts/removed；全identity txHash/blockNumber/blockHash/transactionIndex逐项与根receipt匹配且有效32bytehash/address/nonnegindex。getLogs只是观察，只有payload/address/topic/data/logIndex完全对应成功receipt里已验证log才receipt-backed；receipt missing/failed/identitywrong不可进成功生命周期层。来源SHA要绑定实际log，不只同tx任何行。观察层保留分类缺证。
2 事件按(block,txidx,logidx)全局排序+严格de-duplicate; creation同pool多条冲突不能lastwrite覆盖，factoryidentity缺PRIMARY_UNKNOWN/LOCAL_SHAPE，仅已知primary可升级。related firstswap只成功receipt-backed且在snapshot后；失败/纯getLogs观察单列UNKNOWN不计成功窗口transactions/directional/participants。不凭未排序cache选择first。
3 V2字段名字snapshot/first_observed_reserves，不称真正初始化；PairCreated→Sync可叫creation_to_snapshot_shape，FIRST_AFTER_INITIALIZE_IN_COMPLETE_RECEIPT_BLOCKS撤回改FIRST_SUCCESSFUL_SWAP_AFTER_OBSERVED_SNAPSHOT_IN_PROVEN_WINDOW（没真实init/initialstate证就不宣称从初始化后真正第一笔）。从创建至snapshot缺口也要单列censored，sameTx顺序如实。
4 完整block来源仅实际blockreceipt批次，严格所有receipt状态已知、txidx0..n-1/bhash相同，无conflict/missing；可借鉴O但末项conflict被loader移除仍须原始batchhash关联隔离。窗口含任一缺口/失败补采/malformed/identityunknown则UNKNOWN不把absence当0；false window不得填确定交易数（可提供observed_lower_bound独立字段）。
5 加run级真实fixture：receipt/log blockhash/idx/hash错与removed隔离；getLogs同hash但payload不在receipt不能borrow成功；乱序source晚swap先出现仍选早position；failed swap排除；缺中间块/完整多receiptblock序列缺失不能FIRST；创建冲突/错误factoryprimary不能已确认；sameTx snapshot+swap不可第三方提前；runtimeABI badrange/padding；sourceSHA mismatch停止。至少真实run处理cache到result且检验各输出，not helper常量。
6 全量重跑新repair目录保留old，raw3三实际creation/snapshot（hash/bn/idx各creation/Sync/swap fulltopicsdata/source绝对路径行SHA），候选不足3则shape负例标明；报告≤30给成功层n/shape层n/observed窗口下界/完整窗口/未知first、factorychainPRIMARY_UNKNOWN、economicUNKNOWN。代码测试输入产物SHA/commandsstdout，git只本题明确files commit/status退出守护通知根，不新派/notify一级。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

