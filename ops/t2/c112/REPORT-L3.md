[DONE] L3 每日只读对账脚本与测试已完成

- 新增 `tools/base_liq/sender/reconcile_daily.py` 和 `run_reconcile_daily.sh`：按 UTC 日期逐笔重查 receipt、Liquidated 利润、gas/L1 费并与费用账本交叉核对；读热钱包 ETH 与热钱包/合约借款币余额，并与当日开盘快照计算差额。
- 外部请求使用 UA、单并发闸门、4xx 停止、临时错误退避重试；没有开盘快照或交易回执/利润事件时明确输出 UNKNOWN，不填零。
- sender 首次刷新每日异步写入 `opening_balances-YYYY-MM-DD.json`；结算账本含 loan token 与 S0 对照。
- 验证：`python3 -m unittest test_research`（research 目录）12/12 PASS，含净值与 unknown 对账用例；`py_compile` PASS。
- 未连接 RPC；c2 需在新机填好只读配置后执行每日对账。
