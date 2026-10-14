[DONE] T112 2026-10-14T16:48:30.489439+00:00 K1真实最小交易与收尾已核，gas结算已追加；常设LIVE草案接续

- 实际tx `0xc17fa064d2c74e7f86a8e7ccb779f5dda0c38ccbbcb8eacd8842050b516a2017`，块52603200，canonical0x0c8c6edf…，status0/logs0、确认211≥15，nonce latest=pending2（无待决nonce）；N-1健康模拟0xddeb79ba，输入calldata/签名交易gas200000/maxFee11000000/tip1000000/value0与7e2/5500/pins逐项匹配；预期健康早退，非盈利清算。
- root mainnet.base.org实际40HTTP200只读，物理限速acquire1.15、0签发/0key，未重试publicnode403。R5连续158→198/300余102，无reset。全部request/params/rawresponse/sha/耗时与codehash、ETHUSD/receipt保留 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-k1-closeout-nr2295yf/raw.jsonl`。
- 逐项比较交易块N-1/N：6对owner/contract的USDC/cbBTC allowance→Morpho/contract前后0；EOA/contract USDC与cbBTC余额前后0，contract ETH前后0；EOA/contract在本市场position均[0,0,0]。目标借款人存量[0,1460314905885614,2395026]前后相同，不把目标已有债务说零。合约资金与已用路径资产无变化。
- EOA ETH前19989266450208068wei→后19988790231087989wei；差476219120079wei，正好=77895×6000000+8849120079。总费4.76219120079e-7ETH，块内新鲜ETHUSD2430.44210972、oracle年龄584s≤1230，实费$0.001157423002894；未把预留$0.005369033976679另加到实费。
- 一级16:42独立数据均对上。agy medium1088/guard1085已exit0，核费用/余额/nonce/canonical/allowance等15数据项接受；另2个源码判词不采信：它审的是legacy sender非冻结probe，且“早退前无写”忽略accrueInterest外部调用（整笔revert后状态回滚，实际N-1/N零差已有raw）。root对真正7e2的四行账本0RPC反例实核LEDGER_SEQUENCE，维持拒绝继续发；不冒称完整17/17源码复核。
- 根据本轮明确结算指令，仅给K1 ledger.jsonl追加1行reconciliation_settled（含tx/status/gas/egp/l1/实费/canonical/nonce/逐资产checks/被解决旧SHA）。原baseline/intent/unknown字节前缀不改；3→4行，SHA0acbd56b…→`d8663a62f6dad1390af3aeb12403ad8fb0f8c71525f563cbd5ff73e48598b945`。旧K0悬挂intent账仍186878d3完整SHA不变。历史UNKNOWN留证，实费追加对账替代本tx的预留金额，不重复加算。
- 原冻结probe解析新增人工对账行会LEDGER_SEQUENCE拒，不能据本报告发第二笔/清STOP/改钱码。收尾事实已从UNKNOWN核为EXPECTED_HEALTHY_REVERT，但不清原历史账、不替未来LIVE重新授权。append.stdout/exit与ROOT-ACTUAL-LEDGER-COUNTER.json为实证。
- 实测失败成本取精确$0.001157423（一级约$0.00115），20倍=$0.023148460<0.50，所以普通minProfit=max($0.50,20×实测失败成本)=$0.50。只报告参数结论，尚未改B.0-2发送代码或部署。
- 用户16:46新任务已接：起草7天Base常设LIVE信封，版本四验后免重贴；RH第一，只用1执行器。当前review已退出，下转草案审查；F-R1/F-R2/B.0-2/observer新鲜等未齐不能LIVE。日gas现行P7-v5为20/30/合50，不误沿用旧4；余额40/净亏10/无repay名义上限继续。

实际链路最小交易+预期早退+费用/nonce/逐资产收尾证据齐全，S1最小真钱冒烟已完成；不表示LIVE工程资格全部通过。TUI与一级通报本条DONE。下一T113常设信封草案。
