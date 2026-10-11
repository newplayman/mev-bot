# NJ_MIDNIGHT2 验收（c2-nevm,2026-10-11T16:17:29Z）：现状 NOT_CANDIDATE → 低成本待命（触发=10/30 大到期）
- agy flash-medium 一次;分支 c2nevm/nj-midnight 977a205d;probe2/raw 3 文件 SHA 复核 OK。二级核对 Midnight.sol L638-647:lif 公式属实(到期后 lif = min(maxLif, WAD+(maxLif-WAD)*(now-maturity)/TIME_TO_MAX_LIF),即到期瞬间激励 0、随时间线性爬升)。
- 经济性:10/09 的 62 笔"清算"是偿还 3–773 wei 微尘债务(seizedAssets 截断为 0),Base 批量 tx 毛利 $0.0531、gas $0.0670、净 -$0.0139;最近 10 笔有效样本净收益中位 -$0.1326 < gas 中位 $0.1502(ETH 2 笔/Robinhood 1 笔数据缺 => UNKNOWN)。7 天"67 笔"不代表可赚钱事件。
- 对手:全史 449 个 tx(514 事件)、17 caller/15 sender;top1 sender 51.67%;历史 16 个到期点,机器人在到期后 5–85 秒内即触发(0x8441…dfe、0x6d9d…7d0、0x4a2b…6f4)。自报 8 家 sender 各 >=3 笔,但净收益 <= gas => 自报标 DATA_BLOCKED,二级降为 NOT_CANDIDATE(现状)。
- 日历:未来 21 天 5 个到期点;**10/30 有 29 个市场、已知未偿 >$1.60M**(远大于历史到期规模),10/22 约 $21k。大到期后激励随时间爬升,是唯一可能改变结论的事件。
- 待命(四要素齐全):触发=10/30 到期后 24h 内的 Liquidate 事件数/修复量/sender 分布;监控=10/31 起一次只读读数(agy,Base+ETH 公共 RPC);月预算≈0;到期=2026-11-06。
