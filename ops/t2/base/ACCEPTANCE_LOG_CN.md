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
