# NJ_MIDNIGHT 验收（c2-nevm,2026-10-11T15:54:10Z）：CANDIDATE_WEAK（字面过线,实质被单一发送者主导,待经济性后续）
- agy flash-medium 一次;分支 c2nevm/nj-midnight f51ae002;raw 8/8 SHA 复核 OK。
- 二级复算(raw 事件按 created_at 取 10/04 15:18Z–10/11 15:18Z):67 笔(Base 57/ETH 10),但仅 7 个 tx;62 笔(93%)发生在 10/09 01:45Z 的两笔批量 tx(Base 53 + ETH 9),同一 tx sender 0x5d183c7e…,全部 post_maturity_mode=true(到期后清算);其余 5 笔分散在 10/07–08(3 个 sender)。
- 链上抽查:6/7 个 tx 的 receipt 成功且 Liquidate 日志数与 API 一致(53/1/1/9/1/1);1 笔 ETH tx(0x37f3e473…)公共节点查不到,UNKNOWN。
- caller 口径:7 天 3 个 caller(top1 0x8441…dfe 94.03%);全史 514 笔、17 个 caller(top 0x6d9d…7d0 289 笔、0x8441…dfe 87 笔)。liquidatorGate 全为零地址(无白名单)。
- 判定:按 PLAN "参与者>=3 且无白名单" 字面为 CANDIDATE,但清算集中于到期后批量事件、7 天内独立事件仅 5 笔 => 弱候选。经济性(激励公式、净收益、对手份额、21 天到期日历)全部 UNKNOWN,已派 N-J2(agy,PID 35011)。
