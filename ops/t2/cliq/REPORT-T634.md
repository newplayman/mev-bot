[ESCALATE] T634 T633历史矩阵组件验收完成；真实缺口与最小补证提案交T1K

原件与核验目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t634-t633-offline-trace-matrix-intake-20261016T221948Z`。作者gpt-6-luna/high实际65613已自然退出rc0/log183385B。25产物与4源SHA/bytes全同；manifest dc97d1960ebb8d7c1edf92e635a767c00f87eb92ac095eb0fd47be766a8f69c9；矩阵 c9a37e47904ed5730837b27d7a5b04d237a22a5f0ed129ffdb2bdf62bb7046f3；frame-index29d7efb4。早期失败记录保留。原4tests PASS，根抽2tests PASS；38个矩阵pointer引用均存在，所含input/output逐字同原trace，根抽腿1两余额差同。

三腿直接可见（原始整数单位）：
|腿|recipient输出增量|pool输入增量|
|---|---:|---:|
|1|95843666|39423525578521739|
|2|2876654484792665124208|95843666|
|3|39657182953676682|2876654484792665124208|

各等于对应名义swap量，余额增量由真实STATICCALL返回差得出，不是用transfer参数或日志代替。61frames/17外层balanceOf；DELEGATECALL不双算。EXEC WETH历史模拟0→233657375154943，非已赚；gasUsed0x79612不是含L1证明。

仍缺pool输出实际扣减、EXEC中间币付款后余额、贷款方前后净额，未直接可见一律UNKNOWN。最小提案（未授权）：同原final/N、无override的一次自定义tracer debug_traceCall，1读/建议128KiB响应；其客户端能力及代理余额slot映射未证明，不能承诺拿到全部缺口。prestateTracer diffMode另1读仅备选、不得自动fallback，且最终diff不能替代中间过程。两项若全批最多2读；余5仍未授权，当前新增0RPC。

已另存T1K新增事实/时间边界：原27对/55行carry归档d2d752ce1，end6309/5686/3854582、尾row783ab207、原runtime/块hash同。collector没有逐RPC发收时间；两个mtime仅文件写时刻，不作为网络latency/300ms证据，不重跑补时间。impl两地址同，第三标准impl槽/三beacon槽0不证明无其它代理。

组件仅历史观察性数据与离线复现收件；生产税scope/真实RPC资格接口/全链启动接缝仍NOT_READY。未经T1K裁定不新增读取、不改scope接口、不翻false/PROVEN、不写资金终审、不动sender/生产。
