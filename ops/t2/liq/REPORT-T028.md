[BLOCKED] T-028 C020 batch1 执行结果

执行日期：2026-10-13（主机记录时间为 2026-10-12 UTC）。

## 授权版本与批前核验

- 按用户授权，在新机 `18.188.1.151`、T-025/T-027 同一 workspace、venv 与环境变量下执行。激活前脚本逐项核对并通过：controller `112e9127…`、runner `f3738b21…`、transport `2d8a3f4d…`、funds_path `d85b8ccf…`、runpack `4085c721…`、reconcile CLI `da827ee4…`、C028 generator `2840f2cf…`、manifest `a0691f89…`、live config `17458b49…`、fund config `78ea024a…`。
- nonce 256 的共享 journal 终态为 `RECONCILED_NOT_ONCHAIN`；激活前 `rh_official` 与 canonical 的 pending/latest 均为 `256/256`。
- live config 的策略核验为 batch1、feed、`rh_official`、0 ms、最多 20 笔、零值 EOA 自转账、日 gas `$1`、累计 `$3`、单窗 `1800 s`。原地 `--rehearse` 29/29 闸 PASS。

## 执行与停止

- 按授权停止原长录制（root-launch 1137834、runtime 1137836）。原 sidecar 1433269 在此前 SIGINT 重连后已替换为 1445595；最终通过进程组终止并确认该组退出，随后启动 C020 controller PID 1453934。feedguard 未 ban，激活时 attempts 为 2/6，唯一 lease 归 controller。
- controller 的 C020 录制目录 `/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/recording` 写出 feed 文件。batch1 于 2026-10-12 20:13:22Z 开始，使用 nonce 256。
- 仅一笔达到 canonical `SETTLED`：零值自转账，`gas_used=21000`，journal `spend_usd=$0.0011714409657720`。其中 `eira_az3` route 结果为 `UNKNOWN`（`GateError`）；`blockrazor_us` 返回 ACK。controller 随后以 `RunnerError: canonical fee settled but a route outcome was UNKNOWN; stop before next nonce` 退出，notify spool 记 `C020_BLOCKED`。没有执行后续 nonce/第二批。结果为 1 笔成功结算，19 笔未执行；UNKNOWN=有。
- controller 录制随进程退出停止。初次 SIGINT 只令 R046 runtime 重连；随后按进程组停止原 recorder。guard 记录一次短连接失败，按 300 秒退避等待，未清 ban、未绕过 guard。
- 退避结束后按 accepted `root-launch.py` 原方式恢复只读长录制，输出目录 `/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/r`。socket 路径 76 字节。root-launch PID 1464075、runtime PID 1464076、R040 PID 1464078；feedguard ban=None、attempts=4/6、单一 lease 归 runtime。gzip 文件在 8 秒内从 191,844 增至 247,173 字节，确认持续写入。

## 当前状态

- Batch1 未完成 20 笔，因 UNKNOWN fail-closed 停在 nonce 256；没有第二 nonce 或第二批。
- C020 controller 已退出。长录制已恢复并持续写入，feedguard 未 ban。
- 实际结算 gas 费用 `$0.0011714409657720`；无后续 gas 支出。激活日志：`/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/output/activation.log`；journal 与 notify spool 位于该机 C006 shared journal 和 T-027 output 目录。
- 需一级审阅 UNKNOWN route outcome 与后续批次处理；本报告不请求释放 nonce、不请求重试。
