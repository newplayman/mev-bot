# T275 fix3 到件验收清单（离线准备；不是执行或放行授权）

唯一作者：一级已派sonnet原作者，分支t1/scheme-a-t250-sonnet-20261015T200623Z；基线cf73eb9bc3ca6301046842e2e35bad9ff39fb8ae。新commit/source SHA尚未到件，不预填、不再另派作者。

1. diff只允许tools/base_liq/research/scheme_a_registry.py及指定test_scheme_a_registry.py；对基线核其余源码SHA、先扫新增删除/自动清理调用。不接受悄改普通calls两参/selector/单word规则，不扩大测试discovery。
2. 新证明实际请求必须是eth_call三参state override、B块EIP1898已钉hash+requireCanonical true；原request文件字节SHA、response字节SHA、实际dispatch params fingerprint、id/status/chain/block均能对到T272原件；不得重标eth_getCode、将32字节hash当code再hash、或只信manifest声称的地址/索引。
3. exact probe template：NUMBER/TIMESTAMP/CHAINID在前三word，49×PUSH20 address/EXTCODEHASH写入96+32i，RETURN1664字节；模板/runtimeSHA由真实请求override code核对，虚拟目标唯一，value0，无from/nonce，无额外override。只能此固定形状，不接受任意合约返回“看起来像hash”。
4. 目标地址须从runtime PUSH20推导，再核word地址、去重/49项精确长度及zero/empty-account拒。B前三word须与独立B header/8453一致；B52654112/hash981d8003…原header来源T268。真实原件根DATA/scheme-a-t272-paid-extcodehash-zzuoxfy0/runtime。
5. code_epochs只写有效点[B,B]，不得用L比较结果推整个[B,L]期间不变。L52658792无独立Lhash，只保诊断；代理implementation/配置版本缺证继续UNKNOWN。新proof不能跳过market_id/四feed/vault/scale/price/IRM/仓位母集与快照完整性。
6. 非作者C至少3 raw word抽核（81083正在做，不另派）：address index0/24/48，对应response word3/27/51、byte96/864/1632。BrawSHA37f6fa54c38bbece1c3d8ae55628d1b88b67f8ba222e74dda19366034cd2d8b9；LrawSHA362cf55958245bebe4996247353fdd308020ff8741c389ff2daeaa561f889a4b。回执缺或metadata-only不能算通过。
7. 指定负例：Bhash/chain/meta/原rawSHA/原requestSHA错；runtime错指令或地址序列；重复/错word/长度；额外override；zero/emptyhash；普通getCode与批量proof冲突；L-only当B、B+1当B、epoch区间扩大。均拒/UNKNOWN，旧合法普通模式保留。
8. 只允许批准根下新唯一路径运行固定driver、网络封死、留每例输出/exit。所有业务检验过后才能组新SHA的0RPC真机加载/独立审包；生产部署、任何新RPC/付费窗口、读取钱包key/签发/官方feed重连仍须具体授权。T272两paid已用尽，不复用余额自动重跑。
