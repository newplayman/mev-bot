[BLOCKED] R011B Ohio 实测被磁盘 gate 阻断；不产生计算耗时
范围：R012 已合入基线 `1bef0802bdf39f87e3c3cfc57947f3988d1239a4`；本分支 `liq/r011b-actual` 独立 worktree。
Ohio 只读 gate 命令：`ssh -i ~/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=8 ubuntu@3.18.104.246 'hostname; df -P / /data'`。
原始输出（含 stderr/exit code）：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r011b-ohio-df-gate-20261010.txt`；stdout 显示 `ip-172-31-33-161` 与根盘 Capacity `90%`，stderr 为 `/data: No such file or directory`，SSH exit code `1`。
90% 超过 85% 停止阈值；依任务约束停止所有远端写入/重活，不上传548.468 MiB bundle、不启动 engine；无数据盘可供结果输出。
能力核对：bundle manifest `ops/t2/liq/T001/r011b-bundle-manifest-20261010.json` 标记 int5 Linux ELF source `0a743b4fa408249318db0f7a686658772be7f79e`，SHA256 `dde820f2cf11359404374f15a4bda8018cc2e197bbd56992f018cf20d0071faf`；`file` 确认为 x86-64 Linux ELF。
manifest 另列 int6 `7212295799e82c098afa77e8daa623efa905bc27` 为 Mach-O arm64，不能在 Ohio Linux 使用；不将 int5 冒充 int6。
本地旧报告 `ops/t2/liq/REPORT-T002.md` 记载 strict tape 用 `TapeRpc`、miss 报错且无 LiveRPC fallback；既往两次 replay 均失败，不能作为性能结果。
本次只读 `strings` 在 int5 中看到 `CheckDeterminism`、`evaluate_verified_batch`、`performance.json` 与 p50/p90/p99 字段；静态字符串不证明可用 CLI 的精确性能模式或有效帧→池状态输入，故不据此启动。
计时口径：无 Ohio engine run；真实计算耗时、p50/p90/p99 均 UNKNOWN。recorded wall/mono、decoder 耗时不替代计算耗时。
资源：Ohio 可用盘 gate 不满足（根盘90%、`/data` 缺失）；未启动 engine，故 engine CPU/内存使用量 UNKNOWN（无运行进程可测）；上传量 0B、运行耗时 0s，未部署新文件。
输入与完整路径缺口：既有 tape/corpus 是已记录 NodeFullLog 输入，尚无可证明的 raw frame→executed pool logs/state 有效输入链；不得报告完整 frame→quote/decision 延迟。
未触及18.191.158.48、`~/rh`、密钥/钱包目录；未连接 feed/RPC/WSS，未做交易、发送、服务或系统改动。
建议：等待 Ohio 根盘低于阈值且提供可用数据盘后，重新执行只读容量 gate；当前阻断下不产出 UNKNOWN 以外的 Ohio 性能结论。
