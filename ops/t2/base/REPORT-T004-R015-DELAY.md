[DONE] R015 首轮检查点（2026-10-08T23:16Z）：Base seed 已定位为单笔交易、同一市场3个借款人；前块状态与官方健康公式可复算。
机会证据：同交易地址流显示约 0.315865 WETH/ETH-equivalent 支出换取第三方 899.182993 USDC，按同块池成交比例得到约 139.025 USDC 代理毛差；资金/收款归属和自有 callback 路线成本仍未知，不是实净利。
跨线证据：在清算块前 32/8/2/1 块逐仓同块 position、market、oracle、IRM 读取，三仓均健康；成功的清算事件证明它们在各自清算调用点不健康，现有状态只把变化限于前一块状态与清算调用之间，不能定准确时间或声称首次跨线。
覆盖：Base 最近 30 天边界扫描在首三个 5,000-block 区间遇 PublicNode 403 / public RPC 429 后按规则停止；旧近端窗口、四个head跨度结果不是30天普查。OP 已保存页在当前检查点未命中 Liquidate，历史覆盖仍在采集中。
下一步：沿同一市场/交易继续核交易内 oracle、interest 与仓位次序；只在 Base/OP 新独立样本出现后补少量前态，不扩大失败来源重试。

## Seed 市场、仓位和执行归属

Seed 是 Base 区块 52,346,290、交易 `0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1`，Market ID `0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda`。抵押品为 WETH，借款资产为 USDC，oracle 为 `0xfea2d58cefcb9fcb597723c6bae66ffe4193afe4`，LLTV=86%。三条同 tx Liquidate 事件覆盖三名 borrower；以下“清算前全仓债务”由 block 52,346,289 的 shares、market 债务总额及该块利息 accrual 复算，“repaid”是本次清算额，不将部分还款当作全仓规模。

| Borrower | 清算前债务（名义 USDC） | 本次 repaid | seized WETH | 以 USDC≈USD 假设分桶 |
|---|---:|---:|---:|---|
| `0xaf59…f4eed` | 3,146.713274 | 3,146.713284 | 1.364203631854285442 | $1k–$10k |
| `0xb788…b31f` | 51.310397 | 51.310397 | 0.022244742968327392 | <$100 |
| `0xdf97…81bd` | 9.952457 | 9.952457 | 0.004314716384027518 | <$100 |

USDC/USD 是显式近似，并非此处独立验证的美元报价；按严格定价口径，这三个 USD 桶均为 unknown。该交易共清算约 3,207.976138 USDC、取得约 1.390763091206640352 WETH。三条 Liquidate 的 `caller` 都是执行合约 `0xd12810b19b596347a3afac206d3ca65d08594b3f`；receipt `tx.from=0xacb1aa42c2b87398005f130f110fb4a7d47294e0`、`tx.to=0x583dcfef0d240dc80753f0f0b26513fee27d9b77`。能确认调用栈的执行者地址，不能确认最终经济受益人或其与研究对象的关系。

同一 receipt 显示 Morpho USDC flashloan `4,111.266280 USDC`，logIndex 1382 有等额返还；两次同池 swap 和 WETH wrap/unwrap 还显示执行者付出净约 `0.315864516508456037 ETH` 并向 `0x52aa…` 发送 `899.182993 USDC`。以交易内兑换价代理，两者价值差约 139 USDC 毛额；扣整笔链费的旧估算仍只是约 138.94 USDC 代理值，不能按三笔 Liquidate 平均/拆分，因为它们共享一条交易、同一 gas 与资金流。地址净变化、开始库存、收益接收人、真实可竞争报价及 callback 方案 gas 未全部归属，故最终净利仍 unknown。

## 清算健康度前态与机制

Morpho 官方源码说明 `liquidate` 先 accrues interest，再取 oracle price，并要求 borrower 不健康；因此成功 Liquidate 是清算调用时的不健康证据。[官方 `Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol#L1796-L1826)。健康判断把 borrow shares 通过 `toAssetsUp` 转债务，并依序执行抵押数量×oracle price/`ORACLE_PRICE_SCALE` 向下取整、再乘 LLTV/WAD 向下取整。[同文件 `_isHealthy`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol#L2033-L2075)。Market `lastUpdate` 之后的利息用 `borrowRateView`、`wTaylorCompounded` 和向下取整累加；实现与官方 `IIrm.sol`、`MathLib.sol` 一致。[官方 `IIrm.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/interfaces/IIrm.sol#L244-L257)，[官方 `MathLib.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/libraries/MathLib.sol#L298-L348)。Virtual shares 是 1e6、virtual assets 是 1，share conversion 因而使用 `(shares*(assets+1))/(totalShares+1e6)`，债务方向向上取整。

使用同块 archive `eth_call` 快照：位置分别在 block `52346258 / 52346282 / 52346288 / 52346289`（清算块前 32/8/2/1）读取；市场当时 oracle price 均为 `2412424143535738407370787221`，LLTV `0.86e18`。清算块前一块的三仓债务/LLTV 上限 raw USDC 分别为 `3,146,713,274 / 3,151,539,475`、`51,310,397 / 51,409,461`、`9,952,457 / 9,968,301`，按协议舍入均健康。前 32/8/2 块同样健康；块前累计利息只令 market 债务总额从 `92,433,890,527,109` 增加约 `4,293,865` raw USDC，单靠利息不足以解释健康差额。交易内 log 顺序还记录 IRM rate 更新与 Morpho accrual；oracle 或仓位可能在本块更早的交易/执行顺序中变化。没有逐笔重放或更精细 prestate，跨线边界只能报“最后观测健康在 block 52346289；清算调用已证明不健康在 block 52346290”，不能把块区间缩成时间或声称 oracle 单因果。

按借款债务 nominal-USDC 口径，本样本为两笔 <$100、一笔 $1k–$10k；$100–$1k 与 >$10k 桶为空。该分桶只来自同一笔合批交易，不代表市场总体长尾分布。

## 覆盖、请求与限制

Base 可复用近期 coverage union 为 block `52345896–52355777`（9,882 块），其中仅3条 Liquidate log，实际是唯一 seed tx/3 borrowers/1 market。其后 41 个 1,000-block 近端轮次无新增；head处 500/1,000/2,000/5,000-block四窗各零日志。T005 按30天边界在首三个5,000-block区间遇 PublicNode HTTP 403，另一路 public RPC 429，连续失败后停止；三段未写原始日志，不能据此声称零清算或零收益。

OP 本检查点复用地址日志分页：freeze head `157951060`，30日窗目前累计700条原始日志、689个唯一 event key（11条与旧页重复），筛 canonical Liquidate 为0；游标仍可继续，因此仅是当时覆盖，不是完整30日终值。页面与预算状态见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/scan_state.json`。不把 Blockscout 页数直接当清算总量。

本线只读调用经共享 `RpcPool`，没有直接请求或交易。健康前态原始文件：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/meta/base_seed_health_preblocks_viewprobe_all.json`（32次成功 view/状态读取）；单点 `borrowRateView` 输出在 sibling `base_seed_health_preblocks_viewprobe.json`（8次成功）；先前误用非 view `borrowRate` 的尝试原样留在 `base_seed_health_preblocks.json`（28条成功结果、4个失败逻辑调用）。离线12个 position-health 结果已用保存 raw inputs 独立重算断言通过。误用的 `borrowRate` 失败不代表市场/节点无机会；四次返回的错误分类为三次 JSON-RPC code 3、一次 HTTP 503。shared ledger 中与这四次调用时间窗对应的失败尝试 IDs 为：`ac25db6c1da84d30a63da9449dcf22c4` / `b900926e06214d00aba723f7fdab4d05`、`63dee8b012834f40b5ff43c74fe74b54` / `09b1fcb4a6044439bfe312dc4cd4e830`、`66452af1b44a4f25b79e04839e416248` / `92ec938998424a39b51998e2fdeba3a1`、`c10efa124c1a40fbb302794b6ca7e498` / `1c52d225269a4990aca2458edd9f2168`、`d4b6307ecc9146569e6b696700fbd009` / `cdb2f31654f54772a6a2f36d09b25a28`、`0c8c32fdbf534a44a0bd1f5905ca93a2` / `71706b1731494991b13744fb2ecc0d40`、`323915f806604042b08adc0a4e1f72f8` / `84e2aecec99f4b178dac75520674c368`、`9b97f5fd547748cdaa2c69c2cb872665` / `05978ca7836048d1a00a890f9d90d4d8`。失败响应只保留错误类别，不打印端点配置。正确入口 `borrowRateView` 单点和四点均成功。

共享事件账本为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。当前外置 T-004 数据不超过30 MiB预算；没有 Alchemy 使用，没有付费/新增 source，没有签名或交易。

脚本 `tools/t004_r015_health_probe.py` 负责实际查询和精确公式复算；`python3 -m py_compile tools/t004_r015_health_probe.py` 成功。离线核验输出：`offline_checks 12 states 4 assertions_passed True`。运行 `PYTHONPATH=. python3 tools/t004_r015_health_probe.py` 实际输出四个历史块和 borrower health 数据，见上述 JSON。关键代码只发出 `RpcPool.call`，不直接建网。
