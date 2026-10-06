# rh-hotpath 规格增补 v0.4：落盘与日志优化（实盘主脑 2026-10-06 ~05:00Z，待节点会话审后并入 RUST_HOTPATH_SPEC_CN.md）

> 起因：用户 10/6 04:35Z 要求"每一处优化都不能放过、Python 引擎改 Rust 并优化落盘"。
> 依据：`ops/node/DISK_WRITE_AUDIT_CN.md`（Python 发出后 17 次 fsync 18–48 ms 占执行线程；主线程日志序列化 5–6% CPU）；P3-C1 实测 Rust 全流程 p50 0.716 / p99 1.74 ms，其中意图日志 fdatasync p50 0.351 / p99 1.35 ms（EBS gp3）。
> 原则：**资金安全底线不让步**——发送前意图日志必须落到持久介质（fdatasync 或 O_DSYNC 等价），不做纯内存化。其余一切写盘移出热线程。
> 范围：只改 Rust（rh_ctl / rh_submit / rh_hotpath / rh_engine）。Python 侧不改（用户倾向全部 Rust 化；Governor/账本写盘发生在 outcome 之后、经 ctl.sock，本来就不在 Rust 热线程上）。

## 1. 现状核对（r20/rust-p3c-submit 9c4beaa 源码）
| 位置 | 现状 | 问题 |
|---|---|---|
| rh_ctl/src/journal.rs:143-147 `append_intent` | `serde_json::to_vec(order)` → seek + 2 次 `write_all` + `sync_data` | 热路径上有 JSON 序列化与堆分配；3 个 syscall 可合成 1 次 `pwrite` |
| journal.rs:204-208 扩容 | `set_len` 延长文件 | `set_len`（ftruncate）产生**稀疏区**，首次写入要分配块 → fdatasync 需连带提交元数据（ext4 日志），推高尾部 |
| rh_journal_bench 预分配 | `fallocate`（unwritten extent） | 同理：首写要把 unwritten 转 written，属元数据变更；现有基准测的是"含元数据提交"的 fdatasync |
| rh_ctl/src/events.rs:44-58 `EventsLogger::log` | 调用方线程上 `serde_json` + `writeln!` + `flush`（同步 write syscall，持 Mutex） | 若在热线程调用，每条事件一次序列化 + 一次 write |

## 2. 设计要求
**D1 热线程 syscall 白名单**：触发帧到达 → 请求最后一字节写出之间，热线程只允许：读 feed/logs socket、`stat(LIVE_STOP)`、意图日志一次 `pwrite` + 一次 `fdatasync`（或一次 O_DSYNC `pwrite`）、写排序器 socket。时间用 vDSO `clock_gettime`（不进内核）。不允许：其它文件 write、`openat`、`futex` 等待（无锁竞争）、`mmap/brk`（无分配）、任何 IPC 往返（lease 在本地扣减，不问 Python）。

**D2 意图记录二进制定长化**：意图记录改为固定布局（magic/version/type/seq/order_id 哈希/nonce/tx_hash/lease_id/spend_upper/raw_tx 长度 + raw_tx 字节或其哈希/CRC），在预分配缓冲里原地填写，**热路径零分配、零 JSON**；可读 JSON 由恢复工具/辅助线程离线渲染。槽位对齐（建议 512 B 或 4 KiB，按 D6 实测选）。outcome/abort 记录不在热线程写，可保留现格式。

**D3 预写零的日志文件**：启动时（热线程启动前）把意图日志文件**实际写满零并 fsync**（不是 fallocate/ftruncate），之后热路径只覆盖已写过的块 → fdatasync 不涉及元数据。剩余容量低于阈值时由辅助线程在后台续写零扩容；**热线程永不扩容**，容量耗尽即 `refused{JOURNAL_FULL}` 并停止下单（fail-closed）。

**D4 事件与诊断走环形缓冲**：热线程 → 辅助线程（core 6）用预分配 SPSC 无锁环（定长二进制记录），辅助线程负责格式化 JSONL 与批量写盘。分两类：
- 资金类（sent / refused / halt / outcome 相关）：**不可丢**；环容量 ≥ 4096；环满 → 热线程进入 halt（不阻塞、不丢弃）。
- 诊断类（signal / latency 分段 / stats / feed 状态）：满即丢弃并计数 `diag_dropped`，计数进 stats 与 events。
`EventsLogger::log` 不得在热线程被调用（加 debug 断言或类型隔离）。

**D5 发出后零写盘**：socket `write()` 返回后热线程立即回到摄入；响应读取、回执跟踪、outcome 日志（含 fdatasync）、Governor 回报全部在辅助线程。outcome 写入与 append_intent 不得在热线程上争同一把锁（在途 ≤1 保证时间上串行，但 stats/诊断不得持 journal 锁）。

**D6 介质与写法实测（只测量，不改部署）**：扩展 `rh_journal_bench`（r20/rust-journal-bench）新增模式：`prezero_fdatasync`、`prezero_odsync`、`odirect_dsync`（4 KiB 对齐缓冲，O_DIRECT|O_DSYNC），参数 `--bg-writer-mbps N`（同盘并发顺序写，模拟诊断日志与 nitro 写入干扰）。在节点机两处各跑（n ≥ 2000/模式，`--interval-ms 20` 与 0 两档）：
- EBS：`/home/ubuntu/hotpath/jbench/`
- NVMe：`/data/hotpath_tmp/`（临时、可丢；与 nitro 链数据同盘，正好测真实干扰）
报告 p50/p90/p99/max 与 n；n<30 标 DEGENERATE。**须在无实盘窗口时段跑**（实盘主脑给时间窗）。

**D7 介质决策规则（预注册）**：意图日志放 NVMe 的前提是同时满足：(a) 实测 p99 比 EBS 最佳模式省 ≥ 0.5 ms；(b) 实现"双写"：热线程同步写 NVMe，辅助线程 ≤5 ms 内把同一记录镜像到 EBS 并 fdatasync；(c) 启动恢复读两份取并集，若 NVMe 丢失（实例 Stop）且链上 nonce > EBS 记录 nonce → halt 等人工对账，绝不自动继续；(d) 有 kill -9 / 删 NVMe 文件的恢复测试。任一不满足 → 留 EBS，用 D6 最佳模式。Governor/账本/状态始终在 EBS。

**D8 诊断写盘与日志隔离**：诊断文件与意图日志不在同一块设备，或诊断写入用小批量 + `sync_file_range` 限速，避免页缓存回写突发拉高意图日志 fdatasync 尾部。以 D6 的 `--bg-writer-mbps` 结果决定。

**D9 内存**：可选 `--mlock`：启动时 `mlockall(MCL_CURRENT|MCL_FUTURE)` + 预触热路径缓冲；验收时热线程稳态缺页 = 0（`perf stat -e page-faults -t <tid>`）。

## 3. 验收（预注册）
1. **syscall 审计**：mock-live 10 min（测试区，loopback mock），`strace -f -tt -T -p <热线程 tid>`（或 `perf trace -t`）：触发→发送区间只出现 D1 白名单 syscall，逐类计数入报告。
2. **T_int 分段**：计算 / 意图日志 / socket 写 三段分别报告 p50/p99；意图日志段 p99 ≤ D6 所选模式基准 p99 × 1.5（真实负载下）。
3. **环形缓冲**：真实 feed 10 min：`diag_dropped` = 0；资金环从未满；人为把诊断环调小到 8 验证丢弃计数、把资金环调小验证 halt。
4. **恢复测试**：在 (a) 意图落盘后、发送前 (b) 发送后、outcome 前 两点 kill -9 → 重启 → open order 正确上报且不重发；D3 容量耗尽 → refused{JOURNAL_FULL}；若选 NVMe：删除 NVMe 日志 + 伪造链上 nonce 超前 → halt。
5. **回归**：P2/P3 全部安全测试、黄金 60/60 逐字节、M4 构建失败、符号扫描仍通过；变异：删掉 D3 的"热线程不扩容"检查、删掉资金环满即 halt，各至少一个测试失败。
6. 反规避：测试不得只断言 mock 自身；syscall 审计必须对真实二进制、真实热线程 tid。

## 4. 分派建议（节点会话决定）
- T1（rh_ctl）：D2 + D3 + journal 单 pwrite；恢复工具适配新记录格式（向后兼容读旧 JSON 记录）。
- T2（rh_engine/rh_hotpath）：D4 + D5 环形缓冲与辅助线程；EventsLogger 隔离。
- T3（rh_journal_bench）：D6 新模式 + 并发负载参数；由实盘主脑在无窗口时段于节点机执行测量。
- D7/D8/D9 依 T3 数据再定。T1/T2 不阻塞 P3-C2 主循环，但须在 P4 前完成并过 §3 验收。
