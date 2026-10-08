[DONE] R015 检查点（2026-10-08T23:36Z）：新增 Base WETH/WETH 清算样本；N−2区块末健康、N−1区块末不健康，变化被夹在相邻区块快照间，精确交易内时点未知。
机会证据：该笔 seized−repaid=0.000413889255975858 WETH；receipt 总链费 0.000001869541790618 ETH，条件代理毛净额约 0.000412019714185240 WETH-equivalent，受益归属/严格总净利仍 unknown。
可信度：同币 oracle 在抽样块从 1.0 降为0.9；市场为 WETH/WETH、LLTV 38.5%，borrower、tx.from、caller、收款地址均不同。疑似人工/测试或自清算线索待核，不视为经济价格套利证据。
覆盖：原事件阶段30个RpcPool begin（29成功、1次HTTP503），另用8个begin在实测head/provider上完成N−2四项健康复核。旧oracle/余额脚本曾注入合成head，已修正；相关旧raw保留但路由能力降级。
下一步：市场oracle真实性与地址受益关系未证，不足进入正式shadow；保留异常样本，不再扩展链上读取。旧seed及覆盖边界见下文。

## 新增 WETH/WETH 清算：健康变化、资金流与可达性

独立事件为 Base block `52356126`、tx `0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe`（2026-10-08 23:19:59 UTC），market `0x9197544ad59609e7b6c00b441b2f1fd7e0bf11fc6ea234642b6434949cf14df6`。借贷资产与抵押品均为 WETH（18 decimals）；oracle `0x4a73ed4d1d03a549b42c3962eb9a4b406ea7b5f5`，IRM `0x46415998764c29ab2a25cbea6254146d50d22687`，LLTV `0.385e18`。没有找到该 market 的已存 `CreateMarket` 日志/创建交易证据，也没有 oracle 的验证来源、部署者或经济标的说明。oracle runtime code 在 N−1 的实取长度747 bytes，Keccak `0x129417ca721df2eec1042d97a43ceea09a15c6ee0189838175d5e1c2e4506909`；代码本身不能说明价格是否是真实可成交价格。

### 健康点与oracle观察

Morpho 官方 `liquidate` 顺序为先 accrual、读 oracle、要求不健康后将抵押资产交给 caller，随后执行 callback 并收还款；健康计算按 position shares、market totals、IRM 利率、oracle price 与 LLTV进行协议舍入。公式依据见 [Morpho.sol](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)、[IIrm.sol](https://github.com/morpho-org/morpho-blue/blob/main/src/interfaces/IIrm.sol) 与 [MathLib.sol](https://github.com/morpho-org/morpho-blue/blob/main/src/libraries/MathLib.sol)。

| 观测点 | 位置/债务shares/抵押 | oracle price raw（WAD×1e18格式） | 协议债务 vs 抵押上限 | 结论 |
|---|---|---:|---:|---|
| N−32 = 52356094 | shares 1,490e18；0.004 WETH | 1.0e36 | 0.001490000861815421 vs 0.00154 WETH | 健康 |
| N−8 = 52356118 | shares、抵押相同 | 1.0e36 | 0.001490001206584583 vs 0.00154 WETH | 健康 |
| N−2 = 52356124 | shares、抵押相同 | 1.0e36（复用已存raw） | 0.001490001292780712 vs 0.00154 WETH | 健康 |
| N−1 = 52356125 | shares、抵押相同 | 0.9e36 | 0.001490001307146883 vs 0.001386 WETH | 不健康 |
| N = 52356126 清算调用 | 同一事件还清 0.001490001321513096 WETH | receipt 内无 oracle 读值 | 成功 `Liquidate` 证明调用条件成立 | 不健康 |

oracle 单块历史调用结果：N−7、N−6、N−5、N−3、N−2 的 `price()` 都为1.0e36；N−4 调用失败（RpcCallError，底层HTTP 503）；N−1 为0.9e36。观测把可见变化定位在离散快照 N−2 与 N−1 之间，但 N−4 缺点、没有交易内 oracle 状态/所有同块写入顺序，不能确定实际改价所在交易，也不能断言连续多久。新增N−2独立同provider读取也健康，N−1区块末不健康，因此观测到的健康状态变化被夹在N−2与N−1两个相邻区块末之间；这不是交易内精确跨线时刻，更不能排除块内短暂变化或oracle状态被再次改写。N−8与N−32只作较早健康观测，不推断期间连续健康。

### 角色、资金流和费用

| 角色 | 地址 | 与其他角色的已知关系 |
|---|---|---|
| borrower | `0x17f5c446dc942bfa92209147bec80b644bf1f132` | 与下列地址均不同 |
| 交易 `from` | `0xac72c49f1e847decfe3715e5e11d062abb75bb7e` | 与 borrower、caller、输出接收人、helper 均不同 |
| Morpho Liquidate caller / tx `to` | `0xaf1674ef4bb68bc3b6c3f765d9b42bc9a04af182` | 执行合约；不等于交易 sender 或 borrower |
| WETH 输出收款人 | `0x79ccf5ff30c0e7c8bacf020e270ec246ba50dc72` | 与上述身份均不同；最终受益所有权未知 |
| callback helper | `0xb4cb800910b228ed3d0834cf79d697127bbb00e5` | 与上述身份均不同；同交易操作 Router |

清算事件 repaid `0.001490001321513096 WETH`、seized `0.001903890577488954 WETH`，差额 `0.000413889255975858 WETH`。事件后的 WETH 转账显示 caller 将 seized 全额转给 helper；helper 返回 `0.001903509375710000 WETH`，caller 用其中 `0.001490001321513096 WETH` 偿还 Morpho，并向 `0x79cc…dc72` 转 `0.000413508054196904 WETH`。helper 留下 `0.000000381201778954 WETH`。两部分合计等于清算毛奖励差额。

| 名义规模项 | WETH数量 | USD分桶 |
|---|---:|---|
| 清算前全仓债务（N−1 shares按market accrual折算） | 0.001490001307146883 | unknown（没有同块WETH/USD定价） |
| 本次 repaid | 0.001490001321513096 | unknown |
| 本次 seized | 0.001903890577488954 | unknown |

该市场借款资产不是USDC，不能套用seed的USDC≈USD假设；不得将WETH raw数量直接当美元分桶，也不以零代替未定价。

receipt 的 `tx.value=0`，且清算路径内没有 Morpho `FlashLoan` event；旧N−1 caller WETH余额raw为0，但该项来自有合成head守卫的余额脚本，保留为暂定观察，不作为已验证资金约束。上述日志支持“本笔可由清算抵押品同币偿还、无需从 transaction value 带入本金”的执行结构，但N−1是区块末快照，不能证明同块更早交易没有注资。helper N−1 USDC 余额raw为 `259,787.627206 USDC（raw259787627206 / 1e6；先前小数点错置已纠正）`（同为路由守卫未验证的暂定观察），本交易中 helper 通过 Uniswap Router 以4.710580 USDC作一进一出、净额为零；该存量表明路径另有资本/库存条件，具体作用及受益关系未知。事件轨迹不是对我们自有 callback 实现可复制性的证明。

receipt `gasUsed=311,190`、`effectiveGasPrice=6,000,000 wei`，L2费用 `0.000001867140 ETH`；receipt `l1Fee=2,401,790,618 wei`（即 `0.000000002401790618 ETH`），两项只扣一次，总链费 `0.000001869541790618 ETH`。以 WETH≈ETH 1:1且全体角色由同一受益方控制为额外假设，毛差减整笔费用后为 `0.000412019714185240 WETH-equivalent`。由于 sender、caller、helper、输出接收人均不同且受益归属未证，该数只是条件代理值，不是严格PnL或可竞争报价；WETH市场价格与外部USD价格也未验证。不能将全交易链费人为拆给单 borrower。

现有外置 T-004 artifacts 中未发现对应 CreateMarket/部署交易，亦未证明 borrower 与 operator/receiver/helper 关联。WETH/WETH市场给出的0.9 oracle ratio缺少独立经济含义；人工配置、测试/合成市场或相关方自清算都仍是待核假设。该样本支持“存在同资产、低规模的真实清算执行路径”这一观察，不足以认定市场健康恶化来自外部可交易价格，也不足以认定可套利机会。

### 新事件查询及复现边界

原事件阶段共30个 RpcPool begin：receipt/transaction/header/market/position/oracle/rate 8次；N−8/N−32各5次共10次；同块helper WETH/USDC logs 2次；oracle head、N−7至N−2价格点及runtime code 8次；N−1两项余额2次。29成功、1次HTTP503失败；失败request `79124b1b6ee341dfabec9127a452794e`（N−4 price）。事件阶段主要request IDs：`ac6829a8e6524306b062baf454402bef`, `9602bcc77c3942838ab40ba8b2d82a15`, `bd29ad90284e4c58b03ea4e1f2e1639f`, `1b67e7f0e7ab481a898182488f88c05a`, `48491902a7434a278629540738a17822`, `76f5510bc43744d49b6193b323531122`, `f7abef84c5264852a2d4b1acc2e98d15`, `271f5802e23046fd84c8506e2e8f3435`;其余准确 IDs见相应metadata。之后N−2补点共8个begin（真实head、chain verification、health及4项目标读取）：`78ce24fc49934bd1a21a9e8e63bdfe19`, `83e4d4be5a0043098acfa1f24540668b`, `7f77c0d9e85342fa9a6265474cac95e8`, `94b8f7235a4a4c0ca15998d47991d359`, `577f082a4e374aefb2fc95aa70459988`, `3f7151b4938747c0af79e6e037790c12`, `4950ae0710b44178ab5686c87165f81a`, `ce13bb26b0ef40ff8b6a8e9223244b26`；4项target reads全由 `base_public` 返回。真实 `eth_blockNumber` request `83e4d4be5a0043098acfa1f24540668b` 得52356599，目标块深度475；N−2债务raw `1490001292780712`、上限`1540000000000000`，健康。

可复查外置目录：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation/`，包含 receipt/transaction、position/market/oracle/rate raw、lookback、逐块价格、token logs、prebalance 与请求 metadata；源 Liquidate log 在 `BASE-r015/raw/extension/liquidate_52355778_52356189.json`。本地执行脚本为 `tools/t004_r015_new_liquidation_probe.py`、`tools/t004_r015_new_liquidation_lookback.py`、`tools/t004_r015_new_liquidation_funding.py`、`tools/t004_r015_new_liquidation_balance_finish.py`、`tools/t004_r015_new_oracle_timeline.py`、`tools/t004_r015_nminus2_health_probe.py`；均走统一 `RpcPool`。计算使用 Morpho 官方舍入公式。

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

Morpho 官方源码说明 `liquidate` 先 accrues interest，再取 oracle price，并要求 borrower 不健康；因此成功 Liquidate 是清算调用时的不健康证据。[官方 `Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol#L318-L333)。健康判断把 borrow shares 通过 `toAssetsUp` 转债务，并依序执行抵押数量×oracle price/`ORACLE_PRICE_SCALE` 向下取整、再乘 LLTV/WAD 向下取整。[同文件 `_isHealthy`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol#L479-L489)。Market `lastUpdate` 之后的利息用 `borrowRateView`、`wTaylorCompounded` 和向下取整累加；实现与官方 `IIrm.sol`、`MathLib.sol` 一致。[官方 `IIrm.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/interfaces/IIrm.sol)，[官方 `MathLib.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/libraries/MathLib.sol#L34-L39)。Virtual shares 是 1e6、virtual assets 是 1，share conversion 因而使用 `(shares*(assets+1))/(totalShares+1e6)`，债务方向向上取整。

使用同块 archive `eth_call` 快照：位置分别在 block `52346258 / 52346282 / 52346288 / 52346289`（清算块前 32/8/2/1）读取；市场当时 oracle price 均为 `2412424143535738407370787221`，LLTV `0.86e18`。清算块前一块的三仓债务/LLTV 上限 raw USDC 分别为 `3,146,713,274 / 3,151,539,475`、`51,310,397 / 51,409,461`、`9,952,457 / 9,968,301`，按协议舍入均健康。前 32/8/2 块同样健康；块前累计利息只令 market 债务总额从 `92,433,890,527,109` 增加约 `4,293,865` raw USDC，单靠利息不足以解释健康差额。交易内 log 顺序还记录 IRM rate 更新与 Morpho accrual；oracle 或仓位可能在本块更早的交易/执行顺序中变化。没有逐笔重放或更精细 prestate，跨线边界只能报“最后观测健康在 block 52346289；清算调用已证明不健康在 block 52346290”，不能把块区间缩成时间或声称 oracle 单因果。

按借款债务 nominal-USDC 口径，本样本为两笔 <$100、一笔 $1k–$10k；$100–$1k 与 >$10k 桶为空。该分桶只来自同一笔合批交易，不代表市场总体长尾分布。

## 覆盖、请求与限制

Base 可复用近期 coverage union 为 block `52345896–52355777`（9,882 块），其中仅3条 Liquidate log，实际是唯一 seed tx/3 borrowers/1 market。其后 41 个 1,000-block 近端轮次无新增；head处 500/1,000/2,000/5,000-block四窗各零日志。T005 按30天边界在首三个5,000-block区间遇 PublicNode HTTP 403，另一路 public RPC 429，连续失败后停止；三段未写原始日志，不能据此声称零清算或零收益。

OP 旧首轮检查点（非终值）复用地址日志分页：freeze head `157951060`，30日窗目前累计700条原始日志、689个唯一 event key（11条与旧页重复），筛 canonical Liquidate 为0；游标仍可继续，因此仅是当时覆盖，不是完整30日终值。页面与预算状态见外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015/scan_state.json`。不把 Blockscout 页数直接当清算总量。

本线只读调用经共享 `RpcPool`，没有直接请求或交易。健康前态原始文件：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/meta/base_seed_health_preblocks_viewprobe_all.json`（32次成功 view/状态读取）；单点 `borrowRateView` 输出在 sibling `base_seed_health_preblocks_viewprobe.json`（8次成功）；先前误用非 view `borrowRate` 的尝试原样留在 `base_seed_health_preblocks.json`（28条成功结果、4个失败逻辑调用）。离线12个 position-health 结果已用保存 raw inputs 独立重算断言通过。误用的 `borrowRate` 失败不代表市场/节点无机会；四次返回的错误分类为三次 JSON-RPC code 3、一次 HTTP 503。shared ledger 中与这四次调用时间窗对应的失败尝试 IDs 为：`ac25db6c1da84d30a63da9449dcf22c4` / `b900926e06214d00aba723f7fdab4d05`、`63dee8b012834f40b5ff43c74fe74b54` / `09b1fcb4a6044439bfe312dc4cd4e830`、`66452af1b44a4f25b79e04839e416248` / `92ec938998424a39b51998e2fdeba3a1`、`c10efa124c1a40fbb302794b6ca7e498` / `1c52d225269a4990aca2458edd9f2168`、`d4b6307ecc9146569e6b696700fbd009` / `cdb2f31654f54772a6a2f36d09b25a28`、`0c8c32fdbf534a44a0bd1f5905ca93a2` / `71706b1731494991b13744fb2ecc0d40`、`323915f806604042b08adc0a4e1f72f8` / `84e2aecec99f4b178dac75520674c368`、`9b97f5fd547748cdaa2c69c2cb872665` / `05978ca7836048d1a00a890f9d90d4d8`。失败响应只保留错误类别，不打印端点配置。正确入口 `borrowRateView` 单点和四点均成功。

共享事件账本为 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl`。当前外置 T-004 数据不超过30 MiB预算；该阶段确有一项 Alchemy 读取：`eth_getCode` request `3750db0696e04cbc959558c907bf9e36`，ledger reason=`public_historical_depth_unverified`。同阶段出现 Alchemy `eth_chainId`/`eth_blockNumber`健康/chain验证调用（IDs `ee34e6931bb944bd820c6d2c04f7bd4a`, `91ea4268a4f442478116669ca0e7c68a`, `ba07982895ef44c6b87699c6b3f9aaf0`）；其中 `no_public_endpoint_configured` 的两个调用是 RpcPool 在 `health_check` 中对指定 Alchemy alias 执行的 endpoint-specific 检查，不代表公共池全部失败。账本 23:16—23:30 总计8个 Alchemy begin，其中4个为此类 `no_public_endpoint_configured` 指定alias health/check（另两ID `358eb0f0973044009cd28ef4a982f3cc`, `800ac560d6714c558fdd70e79384504c`）；它们不能作为公共端点已全部失败的证据。其余该区间请求有 `all_public_failed` 的 logs fallback与 `public_historical_depth_unverified` 的code fallback，需按各条单独解释。

**历史路由守卫偏差**：旧版 `tools/t004_r015_new_oracle_timeline.py` 与 `tools/t004_r015_new_liquidation_balance_finish.py` 曾把事件块 `52356126` 写入本地 RpcPool 对象中所有 Base endpoint 的 `last_head`，人为缩小 `historical_depth`。所以这些脚本保存的 `eth_call` 成功响应和 provider metadata仍保留，但不得宣称是在未篡改的归档深度守卫下取得或视为对所有公共端点archive能力的验证。oracle timeline head原始返回 `52356395`，provider `base_public`，request `c80f2c269a3b49a585004b8be89e77ba`；N−2复测head为52356599。真实归档距离均为数百块，远小于清单所记测量深度，但旧调用未用真实观测值执行守卫，不能事后反推为守卫通过。已修正两脚本：timeline必须先经RpcPool获取真实head，余额脚本在历史读前获取head，pool只更新返回该head的endpoint。旧raw不重取、不删除。当前仍将价格/余额视为已观察raw，但路由可靠性降级，结论保持unknown。没有额外网络请求。

脚本 `tools/t004_r015_health_probe.py` 负责实际查询和精确公式复算；`python3 -m py_compile tools/t004_r015_health_probe.py` 成功。离线核验输出：`offline_checks 12 states 4 assertions_passed True`。运行 `PYTHONPATH=. python3 tools/t004_r015_health_probe.py` 实际输出四个历史块和 borrower health 数据，见上述 JSON。关键代码只发出 `RpcPool.call`，不直接建网。
