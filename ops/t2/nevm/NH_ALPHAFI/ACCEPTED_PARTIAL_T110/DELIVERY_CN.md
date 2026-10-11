# AlphaFi / AlphaLend high_t103 清算普查

- 判定句：CANDIDATE_FOR_ECONOMIC: economic_events=105; direct_senders=10; top1=41/105=39.047619%; top1_minus_60pct=-20.952381%; gates events>=1:True, senders>=3:True, top1<0.600000:True.
- 窗口：[2026-09-11T11:23:28.735056+00:00, 2026-10-11T11:23:28.735056+00:00)；所查 eventFilter type exact timestamp=122/122。
- 索引观察 event type：`0xd631cd66138909636fc3f73ed75820d0c5b76332d1644608ed1c85ea2b8219b4::events::Event<0xd631cd66138909636fc3f73ed75820d0c5b76332d1644608ed1c85ea2b8219b4::alpha_lending::LiquidationEvent>`；外层包装类型 `0xd631cd66138909636fc3f73ed75820d0c5b76332d1644608ed1c85ea2b8219b4::events::Event`；包谱系 pages=15/15，事件=122，唯一 tx=122，页游标到尾=True；pinned interface origin proven=False。
- 函数筛选对照：123 tx = 70 SUCCESS + 53 FAILURE；与 canonical events 相交 70，漏掉 52 个带事件 tx，函数独有 53 个且全为失败=True。
- PTB 入口：direct=70；liquidator wrappers=44；lend wrapper=7；other=1。范围仅为窗口内 canonical-event 交易。
- 事件交易状态/Sender：SUCCESS=122/122；event sender=tx sender 122/122；sender=sponsor 122/122。
- 经济事件=105；sender 地址数=10；top1=41/105=39.0476%，与 60% 门槛差 -20.9524 个百分点；actor-day n<5 档=27 DEGENERATE，已从日净总判排除。
- PTB 收款：160/160 explicit transfer 命令中 160 指向 tx sender；113/122 tx 有显式转账到 sender；9 tx 未解析到显式 recipient，逐笔余额 owner 原始 delta 见 RESULT。
- decimals：18/18 相关 coin metadata 返回 decimals；principal/collateral 按各自币种转换；bonus/fee 仅逐事件保留 raw，跨币种合计=UNKNOWN。
- 失败交易 gas：53 笔总计 490358040 MIST = 0.49035804 SUI；gas owner delta 匹配=53/53，差额 0 MIST。
- USD 奖励、net、top3 日净额、5%/10%份额=UNKNOWN：pinned interface has no LiquidationEvent struct definition; canonical event payload has no bonus/fee coin-type field; no historical reward-price response was selected。
- 官方 source pin：66086f430a694d6c952bdae8e8428e69d7c9597e；接口定义 LiquidationEvent=False，canonical implementation origin proven=False，所有潜在 liquidation 入口 proven=False；地址身份 UNKNOWN。
- 三笔真实样本的 event/tx/effects/signature raw 路径、请求 SHA 与字段见 RESULT.json；signature sender 地址派生核对 3/3。
- 外置盘 request ledger：54 行；Sui GraphQL 50 请求；保存响应 53 份，7306643 bytes；HTTP/GraphQL error 均保留 status/body SHA。
- tests：`python3 tools/onchain_research/nh_alphafi_test.py`；离线结果见本轮结尾命令输出。
- 结论为负是可接受、甚至预期的结果；本轮按计算值报告，不作粉饰。
