# 二级验收流水

## T-002 第一次实质验收不通过

- 首轮交付 HEAD：`b4e7be7cd9cb9d522711ad1bd8f071ad22f6d438`；工作树干净，8 项 mock 报告通过。
- 二级代码检查命令：`sed -n '1,160p' research/base/rpc_pool.py`（T002 工作树）。实际输出 `_load_state` 仅在 saved UTC day 与 month 同时相等时恢复，否则返回 fresh；因此同月次日重启丢失月累计。已读 `_record_call` 未见日期轮转检查。
- 要求修复：同月跨日保留月累计、日累计重置；跨月重置；长运行跨日/月同步轮转。要求日期注入 mock 验证跨日重启和运行内跨月。
- 已 followup 给同一 `t002_rpc`（luna-medium），不升级模型。此为第一次实质验收失败；早期导入路径修正/研究依赖等待不计失败。
- 账本估值不能称实际用量数学下界，未知计费与账户基线应明确。

## 二级关键测试抽跑

- T-002：链 ID mismatch 轮转、错误脱敏/失败计数、HTTP 状态码不泄露 URL 或 body，分别实际输出 `Ran 2 tests ... OK` 与 `Ran 1 test ... OK`。
- 初次二级使用 `tests.research_base` 模块路径导入失败；改 `PYTHONPATH=tests/research_base:.` 后通过。属于二级命令路径问题，不计三级失败。
- T-003：非 list 日志响应拒绝、日志写入后 checkpoint 前中断续跑去重，实际输出 `Ran 2 tests ... OK`。
- 合并前须验证最终 SHA / status / diff；修复后的新增测试再抽跑，以上不替代最终版本验收。

## T-001/T-002 首轮验收与合并

- T-001 最终 HEAD `b80d78061e69012de634f483b86d135b539b9036`，报告保留 `[BLOCKED]`，未覆盖 30 天统计与 OP 错链不冒充完成。已核 SHA、干净状态、diff check、官方地址/ABI、外置脱敏 evidence 与原始 PairCreated log，合并至 research/base-line。首轮 3000 calls 为二级探测预算，已修正其不是永久硬限的措辞。
- 二级独立只读抽核（通过 T002 客户端，独立外置账本 `T-002/T2_ACCEPTANCE_RPC_USAGE.json`）实际输出：`{"provider":"alchemy_base","chain_id":8453,"factory_code_bytes":4369,"calls_by_method":{"eth_chainId":1,"eth_getCode":1}}`。
- T-002 修复 HEAD `d00a4d985ac685ae92ae15e479c19081518cf5f0`，核 SHA/status/diff 后二级抽跑 `test_utc_day_restart_resets_daily_and_retains_monthly_usage` 与 `test_long_running_pool_resets_day_and_month_at_utc_month_rollover`，实际输出 `Ran 2 tests in 0.002s / OK`。三级完整 11 mock 通过；修复第一次有效失败后验收通过，未达到二次失败升级阈值。
- T-002 合并 commit `e1cdebd7`；未知成本改为未知、不称估值下界；trace 方法 CU 按官方方法表；WS 官方 raw stream 实际握手失败，未假称免费订阅支持。
- 没有推送，没有合并 main；主树未跟踪 MSGLOG.md / SESSION_ID 保留不纳入提交。
