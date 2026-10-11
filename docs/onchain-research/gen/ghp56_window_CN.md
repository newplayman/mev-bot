# GHP56 指定窗口采集与复算

- 范围仅为 `[82275382,82415567]` 与 `[82416735,82503784]`，分别报告 coverage，不跨 gap 拼接。
- 仅连授权 home RPC `http://192.168.3.111:8547`；RPC chainId 必须为 4663。
- Swap ABI 签名通过运行时 Keccak 生成；V3、Algebra、Slipstream 共享签名，topic 不是协议/工厂身份。
- 目录查询分 2,000 blocks；单请求最大 10,000 blocks；trace 每次严格一个 block。
- 每个 HTTP 请求先 fsync 64MiB 预扣；单 body 流式硬限 64MiB；新增累计上限 10,000 RPC / 8GiB。
- PRE 孤立记录不退预算；UNKNOWN 通信状态保留；HTTP 429 写持久 STOP 标记。
- 每个响应 body、完整请求、params、JSON-RPC id、UTC、HTTP status、SHA256 在外置 `data`。
- 采集可续跑：`python3 -m tools.onchain_research.gen_ghp56_window`。
- 五请求真实 home smoke：追加 `--smoke`；它与全采集共用本片账本及预算。
- 离线重算：`python3 -m tools.onchain_research.gen_ghp56_window --replay`；不读取 summary 作为输入。
- Offline replay 对每份 raw HTTP body 校验请求/响应 SHA、ID、chainId、logs schema、transaction receipt 与 trace 顺序。
- 候选定义为同一 tx 至少两个已验证 Swap logs；按 block、tx index/hash 确定次序处理。
- 真实请求候选 block、逐块 callTracer 和 receipt；日志与 receipt 按 block/tx/index/address/topics/data 绑定。
- ERC20 Transfer 给出 `from`/`to` 地址有符号整数净额；Deposit/Withdrawal 与 Transfer 先全量配对去重。
- trace 只计 CALL/CREATE/SELFDESTRUCT value；失败子树不计，DELEGATECALL/CALLCODE/STATICCALL 不重复计值。
- `gasUsed × effectiveGasPrice` 记录为执行费；L1 fee 与费用规则缺失保留 UNKNOWN。
- 对池地址尝试以候选 block 为 tag 读取 token0/token1、decimals 与区块末池状态；它不是逐 tx 可执行 quote，没有 canonical USD 身份，价格仍 UNKNOWN。
- V2 ratio=`reserve1*10^decimals0/(reserve0*10^decimals1)`；V3 ratio=`sqrtPriceX96²*10^decimals0/(2^192*10^decimals1)`，均输出 token1/token0 整数分子分母。
- 未证明 factory、hooks、受益归属、同资产闭环、换汇或美元锚的净值，不列 strict realized PnL。
- USD、capture denominator、未知上界、G015、P3 `$2450.61`、fleet `$10.6k/day`、Bitquery `$46k/day` 对账默认 UNKNOWN。
- 外置 `sha_manifest.json` 汇总本片代码与每个 data 文件 SHA；原始数据不进 git。

二级首轮有界验收附注（T206）：13tests/主采集10000原响应SHA+ID/包含真实contained原件的离线replay与summary深比通过；两个父原block/receipt/trace身份、ERC20净流/native/gas整数复算一致。段5/6目录覆盖完整，62042多Swap候选，仅772完整处理、61270 pending，不代表全窗经济覆盖。主账10000PRE/POST=704833002bytes，另smoke目录5PRE/POST（全任务10005），初版按out隔离导致smoke未计主上限，通用collector/任意新out续采不认可、不追加网络。源code/tests留子树，本线仅导入已证原件诊断文档；USD/net/受益归属/捕获率及G015经济定档UNKNOWN。
