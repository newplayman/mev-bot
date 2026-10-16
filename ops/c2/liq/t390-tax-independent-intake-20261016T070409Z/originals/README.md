# T384 独立质量独审证据库 (T377两历史Swap税数据组件复核)

本目录为 T384 质量独审第 1 轮非作者独立复核证据根目录。

- `review.json`: 审计元数据、作者与独立复核人身份、全量判决
- `REPORT.md`: 独审报告（严格 <= 60行）
- `analysis/`: 包含独立重算审计结果 `independent_audit_result.json` 及 AMD 镜像清单 `amd_manifest.json`
- `commands/`: 包含每条命令的真实运行记录（stdout/stderr/returncode base64 及时间戳）
- `src/`: 独立审计脚本与业务契约依托
- `tests/`: 包含13项原合同测试及6项深度业务负例测试
- `test_runs/`: 物理执行测试用例产生的运行时隔离文件（只建不删）
