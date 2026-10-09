# G-009 多链资金流采集与机制归类修订报告

- **候选链核验与主网身份澄清**：
  * HyperEVM (999/0x3e7): 官方RPC `https://rpc.hyperliquid.xyz/evm`, 开放 wildcard getLogs, Hyperliquid L1 EVM。
  * Sonic (146/0x92): 官方RPC `https://rpc.soniclabs.com`, 开放 wildcard getLogs, Sonic Labs 主网。
  * Monad (143/0x8f): 官方RPC `https://rpc.monad.xyz`, 开放 wildcard getLogs；官方主网身份待核验，严禁硬填主网。
  * 排除 Arc (5042, 证书失效且报-32701无过滤阻断) 与 Plasma (9745, OnFinality频繁429且备用节点无深度)。
- **核心纠偏与去伪声明**：
  * 移除伪Top20：当前三链仅完成 300 / 3,000 / 300 块局部采样（覆盖率 <1.7%），全窗 `full_window_complete=False` 保留，严禁以局部采样充当全局Top20。
  * 移除未证机制与硬猜：彻底删除按前缀硬猜的“新AMM/流动性池/并行机制”，未获 trace/源码证实前一律明示 UNKNOWN。
  * 跨Token数值核算交割：跨代币 raw uint 比较无经济意义且 CAST REAL 丢失精度，严禁补 gross 充榜；本轮只做采集与文档修订，数值核算交由 Luna medium，UNKNOWN 不当 0。
  * 语义边界：3topic/32-byte 仅代表标准 Transfer 事件形状，不能保证合约具备合规 ERC-20 身份；原生代币与内部调用一律为 UNKNOWN。
- **采集器设计与有界执行约束**：
  * 持续锁定原冻结3日窗口（HyperEVM 47823344-48086863, Sonic 80458021-80643490, Monad 111059579-111917798），不新起 freeze。
  * 采集器实现 bounded 分批与断点续传（resume/gaps），独立唯一文件名，共享 SQLite pacer（≤1.8 rps），429指数退避。
  * 严格禁止 HTTP 错误无限拆分：仅在明确 RPC 日志量超限且 span>10 时受限二分，网络/429错误直接终止当前批并退避，保留 gap 供后续 resume。
- **真实两项离线检查与 CLI 采样复用**：
  * 检查 1（原 raw 离线复用与去伪验证）：测试复用既有 raw 解析，验证无假 Top20、机制归类全为 UNKNOWN、大整数精度无损（>28位数字不溢出）。
  * 检查 2（有界分批与 429 防无限拆分验证）：测试验证 HTTP 429 仅记录 1 次失败不拆分，仅查询超限时受限切分，以及 gap 断点续传精确性。
- **全量采集启动命令与预估耗时（待二级审验，当前绝不自动启动）**：
  * HyperEVM (剩余 263,220 块，span 50): `python3 tools/onchain_research/gen_g009_multichain.py collect-gaps --chain hyperevm --batch-span 50 --max-batches 5265`（约 48.8 分钟）。
  * Sonic (剩余 182,470 块，span 500): `python3 tools/onchain_research/gen_g009_multichain.py collect-gaps --chain sonic --batch-span 500 --max-batches 365`（约 3.4 分钟）。
  * Monad (剩余 857,920 块，span 50): `python3 tools/onchain_research/gen_g009_multichain.py collect-gaps --chain monad --batch-span 50 --max-batches 17159`（约 2.65 小时）。
- **原 Raw 文件 SHA-256（18个既有文件完整保留，零覆盖零删除）**：
  * HyperEVM: `33551d7facfe762c3ea2d7a90529aa7495d5228e456e64218745e30b1346ebd4`, `00b55594dc3a3f4ef46580b1cc69479f13a4dd84f64cf13cedf91984c689d188`, `f6a144719f622610418ea584a0724ff40df6b2d9aead6c5189a19baa462834ae`, `fc8fc51ca3f2288e8283230652317620c453f79dca9d4852a47e03d662008925`, `52792085e67c46e4921d6b135dadf66fd4abab027438dc3137615036cd51d921`, `d17165fb79950c7106a30fc84f83bb02f96f7ef6c4aac3131b4d6f8aa648728a`
  * Sonic: `84b44717ef2c4a7da8be9cacf334b2ad2a1cfda96da8f2850bac3382f79dd9c2`, `138698a0da9140bca241f5eb2b8e10398cfcd301674ad4f9d3863e1ef67d4c7e`, `be8344506820cfad0a15584d1f155631f4bf6dc876ec6fd88fc64e1e37d20aa5`, `0410a6d5aec204aecdf30b1d17a7af52d566d3052b593a04e61c41705902db1f`, `a523d747dd4423f914042a327be21d34106c31aadbab346b0e63cb2c6747c340`, `4f9d0d8d43c551ef40c162a20bb5d7f4a5c14f11f8b482d79eec4f06e5619229`
  * Monad: `c29602c2d67a818f0670bf1e05db4cb17ad3ff7e77aaf64e040520c31530ca69`, `40218a81a5420116ed4810e099bf8420045ad7f2b7a83789a174323af611d007`, `645c68714c75ef464649147a87bb0c8c4a676354c0f4665c70f44edd4569c263`, `72cbceeb84311042af7dad674a7955666a230a7c548d348bc97785bdad33c7dd`, `5ac0224f3e8a239127063b968cb28f5d82037b2d0b824ae649da1b9c3ea0eb29`, `03d02484ad7015f3cf97a6607bd41e2d34353cb38ee3311882c285e15db1bb11`
