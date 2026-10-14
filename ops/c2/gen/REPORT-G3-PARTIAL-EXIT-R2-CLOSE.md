[DONE] G3部分/残余与退出两表两轮部分收口：保映射/链上事件事实，未核退出与净收益皆UNKNOWN，不派同spec第三轮。

实际UTC 2026-10-14T10:24:19.769404+00:00。部分/残余原CSV root独立重算如下（只读、0API/RPC）：
```json
{
  "csv_sha256": "604c5d869f712aaa2ae073655b04255b97820a808c791296cfcb67474631d00d",
  "rows": 2472,
  "unique_positions": 2221,
  "multi_positions": 85,
  "successive_pairs": 336,
  "multi_distinct_tx_block_transactions": 277,
  "multi_position_tx_block_events": 421,
  "median_delta_blocks": 1165.5,
  "changed_liquidator_pairs": 213,
  "changed_liquidator_rate": 0.6339285714285714,
  "execution30_multi_pairs": 2,
  "execution30_delta_blocks": [
    "991857",
    "987399"
  ],
  "post_state_hf_unknown": 2472,
  "net_profit_unknown": 2472
}
```

原REPORT中位987412/赢家变化97.6%/事件417不接收，以上由原CSV实算。residual_amount_usd仅代表后续清算偿还额，不是即时剩余债务；postHF/当前可清算余额/净收益未知，90天缺口56.5天（原coverage口径）保UNKNOWN。执行白名单30样本仅2对，不能由全85仓位推执行套利空间，也不能由小n断言路线证伪。R2 high54241只后台search后被harness退出终止，无新REPORT/数据，不能报修订过；root就原数据纠正收口，不第三模型复跑。

退出R2 root实核30/241/20字段与SHA82aefa54/eda3f4d，独立medium77629认可ID/地址映射、合约仅UniV3/AeroV2/官方Bot缺PT模块，但拒无接口raw的硬编码类别18ERC4626/12PT/21RWA及82行instantDEX/0本金/0等待推广。所有能力仅HYPOTHESIS或UNKNOWN，不以精确地址字典替代ABI/池深/暂停/队列实证；不得原作者PASS冒资格。two rounds可部分接受映射与缺口，不开发未核资产退出、不拓执行白名单。

两表全静态，不构成真正能发单或经济学正利；可达净收益UNKNOWN，新基建/资金占用若未实测不当0。原脚本/报告/两轮raw/独立CSV审证均保在各唯一外置路径，未改生产。nevm预清算/SVR两表T089已PARTIAL收口无新派。

计数明确：277为去重(txhash,block)的交易数；421为加market/borrower后的表内事件口径，不将同tx多仓位事件折成单事件，logIndex未在本表单列时不能声称逐log唯一性。
