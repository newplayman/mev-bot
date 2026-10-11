# G-H 远端迁移

- 目标：`d3-111-claude`（amd-mi50，`/home/d3/mev-research/gen/ghr7_window`）。
- 目录分为 `tools/`、`tests/`、`data/`、`runtime/`；复制不使用 `--delete`。
- 原始响应路径映射只在运行时做；ledger 中原路径和 raw SHA 保持原样。
- 远端作业由 `gen_migration_runner.py` 启动：nice 10、RLIMIT_AS 4 GiB、线程上限 4。
- `gen_migration_freshness.py` 比较 RH 本机头与公开上游头；UNKNOWN 或落后超过 50 块即暂停。
- runner 汇总 task 下已有预算；请求达到 10,000 或累计 8 GiB 即拒绝启动。
- Mac `gen_migration_guardian.sh` 每 30 秒检查远端 PID 与 exit 状态，结束后调用 `t2-notify`。
- 旧 GHr7 合并账为 2,642 请求、11,336,277,713 响应字节及 469,762,048 orphan PRE 保留额；超过 8 GiB。
- 2026-10-11 已迁 root raw、完整 shard-1/2、shard-3 ledger/budget/checkpoint；总目录 8,510,927,155 字节。
- 不足 80 MB 迁移余量；不再复制 GHp 数据，也不再续采或重置预算。
- root PID 21919 与 shard-3 PID 21957 已退出；仅 shard-2 offline replay PID 45424 仍运行；本地 watcher 等其自然退出后再 SIGINT worker。
- 上游公开 endpoint 当前 403/需认证，freshness 为 UNKNOWN；密集 RPC 保持暂停。

父验收附注（T213）：仅部分接受迁移记录和已证原件副本。26个元数据/账本SHA由父本地与远端复核一致，两份getLogs原body ID/长度/SHA一致（其一4351条日志）。旧采集/复跑/worker均已退出。shard-3 raw未迁移、目录不完整，不能宣称全原件迁移或收益回放完成。runner仅启动前freshness检查，运行中无落后>50暂停、全线总线程未实际约束，且工作树有未提交runner变更；代码/测试/子REPORT不合入、不认可通用运行器或新在线采集。已知累计字节超限与freshness UNKNOWN保留，继续禁止新RPC；净利/捕获率/G015经济定档 UNKNOWN。
