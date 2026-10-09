# T2b · EVM 通用「在位套利者(incumbent)」普查工具与首批结果

日期 2026-10-09 · 只读 · 未提交(git)。代码 `tools/onchain_research/evm_arb_census.py`,RPC 池 `tools/onchain_research/rpc_pools.json`,手验辅助 `tools/onchain_research/verify_tx.py`。原始数据与每次运行的 `result.json / cyclic_txs.json / summary.md`:`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T2b/{unichain_6h,ink_6h,apechain_6h,base_test}/`(合计 58 MB)。

## 1. 结论先行(全部为窗口内、已定价子集的**下界**,不外推月度)

| 链 | 窗口(UTC,区块) | swap log | 候选(>=2 swap tx) | 循环套利 tx | 已定价 gross $ | gas $ | net $ | 独立 bot 合约 / EOA | top1 / top3 份额(gross) |
|---|---|---|---|---|---|---|---|---|---|
| Unichain 130 | 6h:2026-10-08 23:30:42 → 10-09 05:30:42,60753883..60775483(21,601 块) | 7,301 | 768 | 117(已定价 115,未定价 2) | 37.29 | 0.08 | 37.21 | 8 / 25 | 0.46 / 0.95 |
| Ink 57073 | 6h:23:30:47 → 05:30:47,58003836..58025436(21,601 块) | 5,897 | 1,414 | 373(已定价 336,未定价 37) | 53.57 | 14.14 | 39.42 | 15 / 70 | 0.97 / 0.99 |
| ApeChain 33139 | 6h:23:30:49 → 05:30:51,51507595..51531589(23,995 块,实测约 0.9s/块) | 81 | 8 | 5(全部已定价) | 0.09 | 0.04 | 0.05 | 2 / 4 | 0.71 / 1.00 |
| Base 8453(对照) | 15min:05:13:09 → 05:28:09,52366721..52367171(451 块) | 17,021 | 2,066 | 356(全部已定价) | 44.96 | 11.97 | 32.99 | 42 / 111 | 0.17 / 0.47 |

- gross/net 均为「已定价且无离群」子集;未定价 tx 只计数,gas 另列(Unichain 5.5e-7 ETH、Ink 1.6e-7 ETH,可忽略),**未定价不当作 0 也不折算美元**。Ink 有 37 笔循环 tx 的利润代币在 DefiLlama 无价(主要是 0x1d6a5f9e…),所以 Ink 的 gross 是更强的下界。
- net>0 的 tx 占比:Unichain 104/115、Ink 334/336、Ape 5/5、Base 342/356。
- 单窗口观察:三条新链上,可被本检测器确认的 incumbent 套利利润都是**个位数到两位数美元/6h**(Unichain/Ink),ApeChain 几乎为零;Base 15 分钟只有约 $45 gross。这与「小而密集的 spam 型套利」一致,但见 §5 的盲区:这是**保守下界,不是真实全貌**。
- 竞争信号(Blockscout,top bot 对 bot 合约的全部 tx,窗口内):Unichain 0x575229dc… 236 笔中 55 笔 revert、0x72901a86… 34 笔中 17 revert;Ink 0x330d0c6d… 12 笔中 9 revert、0x4805c54b… 440 笔中 50 revert;ApeChain 两个 bot 7 笔中 1 revert。revert 的 gas 总额都 <$1(这些链 gas 极便宜,失败成本≈0,不构成进入壁垒)。Base:Blockscout PRO 返回 HTTP 402(免费额度用尽),竞争数据 = UNKNOWN。
- 详细 top10 bot 表见各 `summary.md`。

## 2. 方法(与代码一一对应)

1. 窗口:`--hours/--minutes` 以「head−30 块」为终点,secant 法反推起点块(≤6 次 RPC),并用 `--from-block/--to-block` 可精确复现;窗口时间戳取自首尾块头。
2. Stage 1:`eth_getLogs`(无 address,topic0 OR 列表)取以下事件,topic 用内置纯 Python keccak256 计算(启动自检 UniswapV2 Swap 已知 hash):UniswapV2 Swap;V3 型 Swap(含 UniV3/Algebra v1/Integral 同签名)、Pancake V3 变体、Algebra 带 fee 变体;UniswapV4 PoolManager Swap;Solidly/Velodrome/Aerodrome Swap;Curve TokenExchange(int128/uint256)与 TokenExchangeUnderlying;Balancer V2 Vault Swap;TraderJoe LB Swap。自适应分块(每端点初始上限 + 遇到范围错误自动对半并学习上限)。候选 = 同 tx >=2 条 swap log。
3. Stage 2:候选 tx 取回执(同块 >=4 笔且端点支持时用 `eth_getBlockReceipts`,否则逐笔 `eth_getTransactionReceipt`)。账户集 A = {tx.from, tx.to}。按 ERC20 Transfer(topic 数=3,排除 NFT)累计 A 的各代币净变动;WETH 类 Deposit 计 +wad 且按「原生币被花掉」抵消;**Withdrawal 只扣 WETH、不计原生币收入**(保守,见 §5)。判定「循环套利」须同时满足:
   - (a) 无代币净为负(容忍 1e-6 相对粉尘),且 >=1 个代币净为正;
   - (b) 正利润必须由 swap 场馆(swap 事件发射合约:池/PoolManager/Vault)的净流出所支持(`pos <= venue_net_loss*1.01`),且所有正代币都满足——排除借贷本金、空投、凭空来的代币;
   - (c) 场馆对任一代币都不能净吸收(venue_net_gain <= 0.1% 流量)——排除「把免费代币砸进池子」的单边倾销(开发中真实遇到:Base 上 XDP 代币一次 $350k「利润」就是这类假阳性);
   - (d) UniswapV4 每个 swap 的 |amount0|,|amount1| 必须能被某笔 Transfer/wrap 金额或另一 V4 swap 解释,否则疑似隐藏的原生币腿(V4 原生币池无 Transfer 日志),整笔排除并单独计数;
   - (e) tx.value>0 的排除(`eth_getTransactionByHash`),避免「原生币换币」看起来像白送。
4. 定价:DefiLlama `coins.llama.fi/prices/historical/{窗口中点ts}/{llamaChain}:{addr},…`(每 60 个一批,1s 间隔)。正利润的每个代币都有价才算「已定价」;gas = gasUsed×effectiveGasPrice + l1Fee(OP-stack;ApeChain 为 Orbit,gasUsed 已含 L1 部分,l1Fee=0)× 原生币价(ETH=coingecko:ethereum,APE=coingecko:apecoin)。单笔 gross>$50k 标记 suspect 并从头条剔除(本次所有链 0 笔)。
5. 竞争:对 top10 bot(按 gross 排序;无定价则按 tx 数)用 Blockscout `addresses/{bot}/transactions` 分页(每 bot 最多 25 页)统计窗口内到该合约的 tx 数、reverted 数与其 gas;被截断标 `TRUNCATED(lower bound)`,失败标 UNKNOWN。
6. 输出:`result.json`(全部指标 + 使用的价格表 + 每端点 RPC 用量 + fallback 原因)、`cyclic_txs.json`(逐笔)、`summary.md`;原始 getLogs(gz)与回执缓存于 `<out>/raw/`,重跑同窗口不再消耗 RPC。
7. RPC 纪律:每端点 <=3 rps(令牌间隔),429/5xx/超时指数冷却(2^k 秒,上限 60s),额度类报错(usage limit/quota)即摘除端点并记入 `rpc_fallbacks`,不做代理/IP 轮换;tier0=免费公共,tier1=用户 key(env 变量名,值从 `~/.config/mev-research/base_rpc.env` 读取、从不打印),tier2=Alchemy 最后兜底。本次四次运行 **没有任何一次使用 tier1/tier2**(`rpc_fallbacks` 仅有一条:Base 的 1rpc.io 额度用尽被摘除)。

## 3. 如何复用(20 条链 / 历史窗口)

```
python3 tools/onchain_research/evm_arb_census.py --chain-id 130 \
  --rpc-file tools/onchain_research/rpc_pools.json --hours 6 --out <dir>
# 历史窗口: --from-block A --to-block B  (定价时点取窗口中点,需要历史 RPC 支持 getLogs/receipt)
# 选项: --minutes M  --no-competition  --competition-max-pages N  --workers N  --outlier-usd X
python3 tools/onchain_research/verify_tx.py --chain-id 130 --rpc-file ... --tx 0x...   # 手验
```
新增链只需在 `rpc_pools.json` 添加 `{name, llama, native_price, native_symbol, block_time_s, blockscout, endpoints[]}`。注意:publicnode / pocket(部分) / drpc 匿名等端点**拒绝无 address 的 getLogs**,工具会自动禁用这类端点;选端点时先用 `eth_getLogs` 无 address 探针。`--from-block` 历史窗口需端点保留历史状态(getLogs 通常可以,receipts 视节点而定)。

## 4. 手工核对(原始回执 vs 工具结论,用 `verify_tx.py` 现取回执)

- **Base** `0xd191187b7c88b3f61b12191464a3cde711e30d18b76e506954cfd38318c42e52`(块 52367034,2 swap:UniV2 池 0xd22a82… + V3 池 0xce9076…):V4 PoolManager 先给 V2 池 328.146520 USDC,V2 池换出代币 0xfe550b… 给 PM;V3 池付给 PM 335.645739 USDC 并收回该代币;PM 把差额 **7.499219 USDC(7,499,219 单位)转给 bot 0xb09084…**。335.645739−328.146520=7.499219,与 Transfer [7] 吻合。工具:gross $7.4963(USDC 价 0.9996),gas = 227,139×3,948,039,934 + l1Fee 2,149,175,042 = 0.00089676 ETH → $2.2367,net $5.2596。✔
- **Ink** `0x58ce4f55dcc289295f7e767f0ea57179e13a2de7356fa994c653c3059cb73464`(块 58023441,UniV2 + V3):bot 收 0.575051279 WETH,付出 0.554889900 WETH,净 +0.020161380 WETH(=原始 A-delta 20161379719189002),×$2,479.14=$49.98;gas 263,351×19,058,947,154+l1Fee=0.0050192 ETH=$12.43;net $37.55。✔(这笔 gas 占 gross 25%,是 Ink 上少见的高优先费竞价)
- **Unichain** `0x35e333f90ec1274b99489f61141b075a94f2145c6e855463b3c3a0fb71a7b26c`(块 60766254,V3+3×V4,4 swap):bot 最终收到 7,755,161(6 位小数代币,≈$7.75)+555 wei 另一代币,无任何代币净流出;中间各腿经 V3 池/PoolManager 收支平衡;gas = 1,141,369×2,250,000 + l1Fee 8,591,480,038 = 2.577e-6 ETH=$0.0064。工具 gross $7.75,net $7.7459。✔
- **ApeChain** `0x2c70d034c65b577b8d5a0ccbc519f8bc3415d97ec6e6cc1eb86537f716ab0d83`(块 51516461,3×V3 三角):三个代币均净为正且小(0.2107 / 0.00115 / 0.0000416 单位级),全部来自池子;gas=805,631×101.68 gwei=0.0819 APE=$0.0117;gross $0.032。✔ 这条同时说明 ApeChain 上所谓的「套利」是美分级。
- **开发期反例(说明为何加了 §2 的 (b)(c)(d) 过滤)**:
  - Base `0x08d2ffa7…` 等 6 笔「$217k–$350k」:一个叫 XDP 的代币由非场馆合约凭空转入 bot 再倾销进池换 USDC——不是套利。
  - Base `0x7c2e2a4b…`「$6,955」:同样的 XDP 倾销;Base `0xb7e0f714…`「$114」:bot 把 WETH 解包成 ETH 付给 V4 原生币池,利润实际被 0.0000711 WETH 小费吃光,净≈0。
  - Unichain `0x5be65171…`「$187」:V4 第一个 swap 的原生币腿看不到(日志里 swap1 的一个金额无对应 Transfer),被 (d) 排除。
  - Ink `0xd3f728fb…`「$621」:原始回执显示 bot 自己各代币净为 0,真正的利润约 160.42 个单位(代币 0x2d27…,6 位小数,是否稳定币 UNKNOWN)被转给第三方地址 0x7a50b7…;旧口径把解包的 0.2505 WETH 误当成利润。
  - 这些在第一版口径里把 Unichain 抬到 $2,983、Ink $5,172、Base $145,818(剔离群前 $1.59M),是**假阳性**,已被修正;最终口径更保守。

## 5. 已知盲区(全部偏向「低估」,除非另注)

1. **原生币腿**:V4 原生币池、`msg.value`、coinbase 小费、解包后转出的 ETH 在 ERC20 日志里不可见。被 (d)/(e) 排除的 tx 数:Unichain 71+1、Ink 148、Base 85+10(这些 tx 里可能有真套利,也可能是用户换币,无调用追踪无法区分)。**以 ETH 形式留存利润的 bot(末尾 Withdrawal)被判成 WETH 净负而漏掉**(Base 抽样:仅 WETH 为负的约 68/2,066)。
2. **利润被转给第三方地址**(上面 Ink 0xd3f728 例)或执行合约 != tx.to:A 的净变动为 0,漏计。分账型 bot(tx.to 是路由、资金在别的合约)整体漏计。
3. **AMM 覆盖**:未含 Maverick、DODO、Fluid、Ambient、Kyber Elastic、Bancor、各类订单簿/RFQ(UniswapX 填单)、借贷清算套利。V3 型 Swap 同签名无法区分 Uniswap/Algebra/Sushi,故「池型混合」按事件签名而非协议品牌。
4. **私有/打包 tx**:只看上链结果,看不到被 builder 拒绝或没上链的竞争;revert 统计只覆盖「到该 bot 合约的上链 tx」,不含从未上链的失败。
5. **多腿 spam 与一次性 bot**:Ink 的 top1(0x5c4b80…)占 gross 的 97%,但 tx 数只占一部分;Ink 另有 0x4805c54b…(215 笔 cyclic、gross $0.17、net $0.15)这类「每笔几分钱的 spam」,按 gross 排序会被淹没,看 tx 数份额(Unichain top1 0.56 / Ink 0.67 / Base 0.21)更能反映数量竞争。
6. **定价**:窗口中点的 DefiLlama 价,对长尾币可能偏差大;无价代币计入「未定价」。Ink 有 37/373 未定价。未做 outlier 之外的流动性/可兑现性检验,故 net 不是「可实现利润」,而是「按报价计的账面差」。
7. **窗口代表性**:Unichain/Ink/Ape 为 6h 单窗口,Base 为 15min 单窗口,时间在同一天的亚洲上午/UTC 夜间至清晨;**没有**做日内季节性、也不能用于推算月度收入。链刚上线的头几周与本窗口不同,需另跑历史窗口。
8. **RPC 用量记录**:最终产出的 `result.json` 里的 `rpc_usage` 来自缓存重跑(调用极少);首次抓取的实际调用量(每链约数百~两千次 getLogs/receipt)在开发迭代中被覆盖,未单独留档;`raw/rpc_usage_cumulative.json` 自该功能加入后才累计。免费端点实际遇到:Base 的 1rpc.io 在逐笔取回执过程中返回 usage limit 被摘除(请求数未记录);其余无 429。Base 的 Blockscout PRO 返回 402,竞争数据 UNKNOWN。
9. **阈值**:循环判定中 1e-6 粉尘、0.1% 场馆平衡、0.5% V4 金额匹配均为经验值,未做敏感性分析。
10. 工作区里另有未跟踪的 `morpho.json`,**不是**本任务产生的,未触碰。
