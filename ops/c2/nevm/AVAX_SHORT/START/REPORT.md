> 二级验收修正：原 Guard1747299读错路径；12:19:48Z已替换为1775179，实际闸门为 t106_nc/rate_gate.json。实际元数据以 C2_ACCEPTED_JOB.json 与 c2_actual_verification.txt 为准。采集器未重启。

# AVAX 恢复任务启动报告 (AVAX_SHORT/START)

- **任务状态**: `STARTED` (真实独立后台进程运行中，未发生错误)
- **进程信息**: PID `1747294` | PGID `1747273` | Guard PID `1747299` | 进程存活: `true`
- **请求账本**: 初始 `40,000` | 当前采样 `40,164` | 上限阈值 `55,000` (未重置，Fail-Closed)
- **并发与限速**: 全链路强制 `--workers 1`；官方公共端点限速 `rps <= 1.0` (仅免费层 43114)
- **速率熔断门控**: 连续 6 次 HTTP 429/403 触发不可捕获 `exit 75` + 写 `PAUSED_RATE_GATE` 并停机
- **资源硬约束**: `nice 10` | `ulimit -v 3145728` (3 GiB) | 单次最长时限 `14.0h` | 磁盘上限 `3 GiB`
- **安全隔离**: 独立目录 `/home/u00/mev-research/nevm/t106_nc/avax_resume_20261013T1200Z`，原始代码只读保留
- **离线预检测试**: 7 项 Mock 安全测试全部 PASS (熔断退出码 75、成功重置、跨进程持久、账本防篡改)
- **其他任务隔离**: NDF (PID `3769684`) 保持独立运行，未受任何干扰
- **监控与交付**: 后台 `guard.py` 实时守护；交付文件均已同步落盘于 `ops/c2/nevm/AVAX_SHORT/START/`
