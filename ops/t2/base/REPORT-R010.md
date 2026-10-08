[DONE] R010首版已验收：OP分层50/801详情，Base既有373条曲线自洽；全801采集继续，Base全历史仍不足。
机会证据：OP严格同币sender子集34笔，奖励减API报告费按WETH/ETH 1:1的中位数0.000459982 WETH/P90 0.003032966；完整净USD unknown。
条件余量：OP49笔固定lot净阈值中位数2183秒/P90 13048秒；历史source余额未核，不能认定真实可达或竞争证伪。
竞争样本：OP50笔tx.from top1/3/5=42%/76%/90%，跨pair batch未知；Base373tx中多pair24（6.43%），不外推全历史。
下一步：luna-medium继续OP801详情至预算/失败/01Z，保留费用及native缺口；Base大跨度来源未通，暂无新增待批。

920bb45f（含cd2279b8）已核合并。二级验收发现旧版P90索引误取P91、曲线缺floor/同秒分支，三级已修复；二级实际抽跑两项已知正确结果/边界测试2 passed。原命令输出sample50_analysis_command_output.txt已实际读，fee 50/50、curve49/49、transfer complete50/50、严格子集34且34正差；数据为确定性等距时间索引，不是随机总体。余额观测97320，共享账户不归因单任务。

完整细节与方法见REPORT-T003b-OP.md及docs/base/T003B_TPDA_BREAK_EVEN_CN.md。Base0c838453原始索引已读：20pair period覆盖393事件，373可恢复前驱事件全部匹配，其中22floor/351非floor，剩38每pair首事件前态未知；异币同块价缺失，不能把raw币数相减或用后来的mark作净利。
