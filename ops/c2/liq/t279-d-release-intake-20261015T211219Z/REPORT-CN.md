# T276 G2-D Release 交付收据验收报告

## 审查概要
- 验收任务：T276 G2-D release 测量口径补正交付之有界非作者收据验收（Model: Gemini 3.8 Flash, Tier 1 Attempt 1）。
- 被审原件：T274 Luna-xhigh 自然退出（exit0）产物 `/data2/liq-g2-d-xhigh-20261015T195401Z/out-release-followup-20261015T204913Z`。
- 本次操作：0新RPC / 0编译 / 0测试运行 / 0签发 / 0派子执行器；全过程仅通过既有 SSH `d3-111-claude` 只读核验原件与汇总统计。

## 五项核心核验结果
1. **profile=release 真实性 [PASS]**：
   - 原命令严格携带 `--release --locked --offline -j2`；构建日志明确记录 `Finished release profile [optimized]`。
   - 测试二进制 `target/release/deps/release_followup_20261015-6e40fe47fd86182a`（1524104字节，SHA256 `97b43c72b50a13815fb33d77f569e0562aacce9177d608e8e3ec88bb18f4293f`）。
   - 全工作树 `Cargo.toml` 无 `opt-level=0` 规避优化；隔离实验锁（SHA256 `d7cfe7c26ba6a22de7f1d724fdb9b75dd959f3d00f9f5ac18a2205b6eed8edef`）明确声明未合流公共锁（PENDING）。
   - 源码差异仅新增 `rh_discovery/tests/release_followup_20261015.rs`（SHA256 `5f149e29...`），核心算法 0 变更。
2. **单进程常驻加载模型 [PASS]**：
   - 进程 PID 3157533（shell）与 3157534（helper）；一次性加载 3 笔真实 N-1 fixture，启动建图耗时 25.23ms 独立排除于稳态之外。
   - 严谨区分样本口径：unique真实事件数=3；warmup=15次（每事件5次）；steady=150次（每事件50次）；未将重复调用充当独立状态。
3. **800µs 硬预算与逐事件延迟对账 [PASS]**：
   - 搜索调用为完整 `DiscoveryService::search`（含枚举、报价及 amount 搜索），硬限 `max_cpu_micros: 800`，无调大预算作弊。
   - 独立有界重算 steady 150 次调用：p50=122.225µs / p90=143.731µs / p99=158.327µs / max=162.082µs，裕量 637.918µs。
   - 分母 150 项中：TRUNCATED=0、deadline_hit=0、UNKNOWN=0、REJECT=0，全部返回 Unsupported（安全审计模式预期行为）。
   - 历史 T263 debug 数据（819~820µs，TRUNCATED=3）明确标记为 `PROFILE_DEBUG_NOT_VERDICT`，隔离于性能判定之外。
4. **统计对账与覆盖缺口承认 [PASS]**：
   - REPORT、RESULT、manifest 与 raw log 严格 100% 对账。
   - 如实承认覆盖缺口：基线 K1 53 笔中仅覆盖 3 笔，其余 50 笔仍为 UNKNOWN；240 笔非 EXEC 状态仍为 UNKNOWN；不借速度假充全覆盖。
   - 中继 9642、端到端网络段（20ms/5ms）及生产 fdatasync 仍如实判定为 UNKNOWN，无虚构桩数据拼凑。
5. **无新网络实验与安全扫描 [PASS]**：
   - 离线参数 `CARGO_NET_OFFLINE=true` 有效，0 新 RPC、0 外部端点、0 真实签发。
   - 交付脚本与 diff 深度扫描：0 处文件删除（0 rm/unlink/shutil）、0 处私钥落盘、0 处宽 ps（仅使用 `$$` 记录 PID）。

## 验收结论三元组
- **release 计时收据是否可信**：**可信 (CREDIBLE)**。编译、二进制、命令日志、逐事件纳秒记录与哈希链完整闭环，无调大预算或造假。
- **该 3 状态 800µs 是否可判断**：**可判断达标 (DECIDABLE / PASS for 3 states)**。在所测 3 笔已采真实状态下稳态 100% 优于 800µs（最大 162µs）。
- **工程完整性是否仍 partial**：**仍为局部实现 (PARTIAL / INCOMPLETE)**。状态覆盖仍有 50/53 EXEC 及全部非 EXEC 缺口，锁合流仍为 PENDING，网络段仍为 UNKNOWN。禁止通盘标记 DONE。
