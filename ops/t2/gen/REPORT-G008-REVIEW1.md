[DONE] G008首轮审查完成，首版未通过；任务/12小时观测未完成。
- 三级首版eaefebb49273a483f0ffd5b70b2bc7ebf0252c05，4个本任务新文件；父实际git show/关键代码片段核验。
- 父抽跑multi_output_order_preservation与api_status_filled_without：2 passed, 15 deselected。证明辅助函数部分行为，不证明循环已集成报价/真实Fill。
- collector run_bounded只poll/process/append/save，不调用真实quote或Fill receipt reconciliation；evaluate_order_quote_pnl有gross_val=0.0占位。
- OrderQuoter仅解订单/ResolvedOrder，不能当AMM路径报价；缺route discovery、多输出全部义务对应路径和gas成本闭环。
- 原API response body未保存，仅raw_bytes_len；open/limit50查询缺分页与已见hash状态跟踪；既有订单未刷新全部cosigner/output字段。
- 同级agy cleanup正在ownwt处理误称报价；下一collector阶段补原raw、分页、状态及有效覆盖；Luna medium按INBOX负责真实QuoterV2报价/Fill集成。
- 未合入、未启动12小时观测；不以17离线测试和辅助函数齐全当任务完成，不把未知净利补零。
- G002b PID15709全Transfer仍续采，不暂停；G005已证据不足收尾。
