你是三级直接执行器codex gpt-6-luna high（资金记账路径代码例外）；不再委派，不改TASKS/AGENTS/他人树。按一级2026-10-13T22:51Z新裁决，只记账价、不影响交易决策或风险放行。
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory 或 TempDir Drop 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff。临时目录用 tempfile.mkdtemp() 或 Rust keep()/into_path() 只建不删；命中自动清理时交执行器机械替换后复跑，实质内容按原证据保留。
新WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-cash-onchain-price-20261014，branch liq/rh-cash-onchain-price-20261014，baseb6bc75bf。独立final cash包另WT在跑，不编辑它；交固定commit待二级合并。
新增独立链上价格reader/原件留存→cash_evidence_adapter规范化输入（不能仅虚构source字符串）。优先RH Chainlink ETH/USD AggregatorV3若可验证存在；无已证可用地址时规范WETH/USDG池块末中间价；读失败/身份/时间/decimals/reorg缺证UNKNOWN，不填0。
已核配置config/contracts.toml：chain4663 WETH0x0bd7d308f8e1639fab988df18a8011f41eacad73/18，USDG0x5fc5360d0400a0fd4f2af552add042d716f1d168/6；config/watchlist.medium.json规范V3 WETH/USDG候选0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca与0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a，地址须配置并实际token0/token1/decimals/factory核验。
官方参考 https://docs.chain.link/data-feeds/api-reference 与 https://docs.robinhood.com/chain/data-streams/；主搜索尚未找到RH ETH/USD已部署Aggregator地址，不能拿Ethereum地址或Streams合约当Aggregator，也不能把搜不到当链上不存在。确切Aggregator未知可明确优先源UNKNOWN并走用户准许的池价备选。
1. 同一已canonical blockHash，用EIP1898 requireCanonical读取，header前后核/hash/chain4663；所有raw请求响应、endpoint身份、block/hash/source/pool/聚合器、decimals/roundId/updatedAt/answeredInRound或sqrtPriceX96保留SHA与价格单位。
2. 聚合器answer>0、decimals、updatedAt≤目标block时间且有效期/round完整。V3池slot0 sqrt价格正确token次序、平方/Q192/decimals，用整数有理数换算避免float；标明USDG计价/美元记账代理边界，不冒充独立USDG脱锚审计或交易可成交价。
3. 输出原raw byte SHA与规范化artifact SHA区分、canonical block来源绑定、native/WETH记账价格可消费。禁ETH恒价/随意approved flag/其他代币固定USD计价；非covered资产UNKNOWN。只记账，不接报价decision/minProfit/gas风险放行模块。
4. 模块mock测试正反两种token次序、decimals、小/溢出平方、wrong pair/hash/chain/stale/reorg/zero liquidity或price、缺Aggregator拒、读取错误→UNKNOWN。原cash adapter7回归正确feature，在AMDsource/config manifest前后同。
5. 允许最多24次实际只读RH RPC，仅ssh d3-111-claude家庭AMD http://127.0.0.1:8547；主机总每request≤4/s，无key/key2/auth，无外部RPC/WS。历史数据闸target≤synced_head−100且eth_syncing非初始重同步；使用现有已同步historical块例如87743517、不要声称当前实时价。所有调用计数含health与metadata，超24或UNKNOWN停止追加。不读钱包/交易/trace。真实端点响应证明池价adapter，不证明当天完整现金桥。
硬线不签发/send/LIVE/STOP删除/部署/服务/生产feed/节点~/rh/秘密/家用路由；禁止删除含tmp/mock。Mac不cargo/重计算≤300MB；AMD nice10/prlimit4GiB/jobs1，与并发测试实际总RSS≤8GiB，线程≤16；target外置复用已有缓存。18min短单精确截止由二级给，后台实际PID/有界guard/原log/exit，失败原件保留。
REPORT-RH-CASH-ONCHAIN-PRICE-SOURCE.md≤20行，首标签/commit/clean、原源响应SHA/计数/地址证据/来源状态、AMD原测试和before/aftermanifest、缺项UNKNOWN。最终bundle还需独立集成，不能称实盘放行。
