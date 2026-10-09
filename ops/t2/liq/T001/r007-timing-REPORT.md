[DONE] R007 五笔 T8 历史时序回放与零发送门验收
日期：2026-10-09；分支：liq/r007-timing；实现版本：基线 d064426d + 本分支提交待定。
结论：五笔真实 wsNET 主市场 Liquidate 事件均用真实 X=B−600 前态重算，并进入当前 timer/operator 路径；仅历史仿真，未观察 Ohio 实时钟。
选择规则：T8 原始 q1_events.json 按来源顺序取前五笔 distinct、主市场、receipt 含 Liquidate 的有效事件；不按预测误差筛选。
事件源：/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/q1_events.json；SHA256 00b8c59842bba467ba900a981f3e0fc983624bb1d1659c8d9b903201c3cf6028。
验证事件：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007/events-verified.json，SHA256 f7a1ab4d7d308dd054df2252225ffab13964346a5e711a03f738b6e506b9cdb5；回放合并：同目录 reconstructed-five.json，SHA256 836c812dc4e3b756371e2d186be8dd8a77b335813d8429999dd30eeb518abff3。
算法来源 t8_morpho.py SHA256 6f101186c5da200b21b77772f1cb9115b749ae3e474e2a4b35b51e4bd8e216d3；回放为 HISTORICAL_SIMULATION，每笔 X 的实际归档输入绑定 eth_call params/response/result SHA，canonical block hash 查询前后相同；固定 B−600 状态，oracle 用 blockOverrides.time，利率按 T8 rateView 常数累积。
样本：tx | 事件B/time | 前态X/hash | 预测T/误差 | 当前gate | 原始物理ledger行。
1 0x782646499fb194fc6b80ec8d90d11c08d479153aec297478b170765facd4f996 | 83906333/1791523200 | 83905733/0x8ed97910c48869454c89d17570e2571ebbfa31a4823ee77f3e6eb92aa97218d1 | 1791523200/0s | s0_positive_usd_flip | 22–32。
2 0xfb433a417dbccdd6a8ce6c7736056f56e565032304f207607692f8e652897286 | 83578664/1791489612 | 83578064/0x6cf61db08bab98213da0e9b69f2172d465741a48aba1fd00097b08ebe6e549ca | 1791489612/0s | s0_positive_usd_flip | 33–43。
3 0x788c110558fc2194b3b39b0699b720c68d78c99de1533b2e38df4ea4f4e0f479 | 83560562/1791487764 | 83559962/0x8499a9e8303f3fa45133f42e1b9fb780af7010686a913ed51907518e57d7c665 | 1791487764/0s | s0_positive_usd_flip | 44–54。
4 0x96c301c7e8de6779b73c0933611de0e45a7c6108dde395018ff60213942a02a2 | 83544471/1791486123 | 83543871/0xcd0f0dc5a5f07618e5420cc2039e5aa3d163767f4021e455614eb20d3e9128c5 | 1791486123/0s | drift_t_star_within_10m | 55–92。
5 0x6f187743c22aaa5cbfcbe8759dc9383fb8b671a44e47fe3f71d3e6f435c115ff | 82994739/1791429606 | 82994139/0xb0cc06ae52b09739ebf65631c2fb92066917345dcc7c54cf379131db259f70d9 | 1791429606/0s | drift_t_star_within_10m | 94–132。
物理RPC原账 rpc-events.jsonl/rpc-responses.jsonl 各147行，SHA分别 29081a2033cff5931cbd14605bbc289c94772307c3b4e8d29cbf19b98a213df6 / ed1514b1a346b9b2a09957bd829898b787fd6fb64d47081de1b078cd26e60762；预算147/260，余113，无429。
唯一映射 rpc-ledger-seq-map.jsonl SHA 7ae1947c95af09e6acd4c006e1b0bb18e54b2f97c3affefd3ddde4c4d1ca242；147物理行，旧 request_index 有25条重复额外行，按物理序与响应SHA一对一保留；最小间隔10.00017s，<10s为0。
行93是重复 request_index=88 的独立 eth_call（params SHA 4c4b2cdb803dc16101775d1e4bd7a16401a0ba1d5f32de89d9ae0a18a6ea44c5），不属样本4/5参数绑定；因此4为55–92、5为94–132，未覆盖、未重配该行。
当前 timer 完整计划每笔3次：S0偏移[0,+100,+200]ms；drift偏移[-500,+500,-1500]ms；共15个计划slot，dispatch均DISABLED，偏移仅为计划模拟、未执行RPC attempt。每个模拟due均在due+250ms内；条件性的would-dispatch不代表真实触发。
五笔各自经当前 operator.prepare、进程内一次性 Account.create 签名、operator.dispatch；每笔仅验证一个 offset=0 的operator路径。最终stdout `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007/operator-five-freeze-v4.stdout` SHA 326594b36e743c79c0d0e306c774be227bad9d2ff95f59bd3e5581ac4ef09943。
五笔pre_send_check均返回，实际dispatch_guard各成功1次，approval/expiry、前后LIVE_STOP、clock、due、quote、lateness≤250ms检查完整通过；随后本地NoNetworkRpc stub抛SendWindowCancelled。RPC stub调用1次/笔，但network opener=0、transport_calls=0、network_attempted=false、broadcast=false。临时签名不落盘；approval是本地测试构造，不代表生产授权。
代码验证：pytest -p no:cacheprovider --basetemp='/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007/pytest-full-20261009' tests/test_liq_wsnet_timer.py tests/test_liq_wsnet_continuous_runner.py tests/test_liq_wsnet_operator_rpc.py tests/test_liq_wsnet_operator.py → 104 passed；stdout SHA d495940b1c1917e0f4047c989cc631fdf6b247ffc8104f06b2ea100839dfe413。
限制：当前历史输入与真实预测误差为0秒仅说明这五例按T8模型/归档输入重算结果；真实 nonce、实时报价、route 可执行性均 UNKNOWN，不是 production route READY，也不证明真实 Ohio 准时观察。
本回放只替代实时≥3事件部分；六小时 window4 仍需完整核对。37m52s失鲜段保持原说明，本任务未修订。
