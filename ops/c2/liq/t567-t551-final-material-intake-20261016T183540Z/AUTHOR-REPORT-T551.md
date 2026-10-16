[ESCALATE] T551 — 交付齐备；需一级复核冻结源暂态误编辑事件

## 结论

T551 v3.1e 最小 unsigned calldata / producer clock 接缝已落入新证据根；AMD x86 release、Mac 外置盘静态 aarch64 release、两条 T544 历史 golden 的完整 writer 输出、目标回归和独立预检材料均已完成。没有部署、启动/停止影子、签名、发送、真实 feed/RPC、生产账本写或钱包操作。交付目录：

`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t551-20261016T173029Z`

本报告以 `[ESCALATE]` 标记，是因为执行中曾短暂误改 T535 冻结源，需一级知情复核；恢复与完整性证据如下。

## 冻结基线与源差异

- 改码前收据 `baseline/BASELINE-RECEIPT-T551.json` SHA256=`b0a8b14cc152d32b1537aa0cc96a334a1d7e7470435f6b9be1d2c9fb4c5fa650`。权威输入为 T535 已交付源与包；T535 包 SHA256SUMS `27b78367cab172d4a7c690148996751b1876f6418e9de4cc7c652b89a2399460`，二进制 SHA `0e9a5e31c4b08491ed5da039bd49cdceff6b4d08dbf4bc9cd3c9cd05436af5fc`。
- 复核 T535 ARM 源 manifest 257/257 精确一致；T535 package-final 的 7 项校验全部 OK。关键原文件哈希恢复为 `g2_contract.rs=5b786f...0105bf`、`g2_live_shadow.rs=82e41a...4a95`。旧包、旧报告和旧 manifest 未修改。
- T551 当前源 258 项，manifest SHA=`b97dbd9b0f9cebec2b6fe52d9e6ceb1cbe6bdcf0494309987f78f2f60047ad3d`。对 T535 基线 257 项：255 项逐字节相同；仅 `rh_preexec/src/g2_contract.rs` 与 `rh_preexec/src/bin/g2_live_shadow.rs` 两项改动；新增 `rh_preexec/tests/fixtures/t551_public_golden.json`。见 `FULL-SOURCE-DELTA-T551.json`。AMD 对同一 packaged manifest 258/258 校验 rc=0。
- 未改 encoder `g2_calldata.rs` SHA=`52385b97f5db38f34baa1300f7b556fc063af73847c3e8ebf2b3012f5f6c9eca`、Stage-A 原语 SHA=`6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14`、Cargo.toml SHA=`352dace04d1e4228406d03e49ddb1d6c2e3e0e7c314945a983684adbff3d2bdf`、Cargo.lock SHA=`8ae6f7c6f3c88a889e44a867dfce8bc12dbb5bff623a3cc1c373d7a7242c5140`。
- 误操作说明：曾短暂用补丁工具写入 T535 冻结 Mac 源的 `g2_contract.rs` 与 `g2_live_shadow.rs`，随即反向恢复。当前两文件 SHA 与冻结 manifest 精确一致，T535 全 manifest 257/257 复核 rc=0；没有改动 T535 包、清单或报告。该暂态写入不符合本任务“旧源只读”的约束，故提交一级复核，不隐去事件。

## 实现与样本

- `g2_contract.rs` 的封闭 unsigned projection 追加 `calldata_hex`、`max_block_number`、`deadline`、`min_profit_wei`，并追加 `calldata_constructed_mono_ns`、`producer_boot_id`、`clock_basis`。非最终结果没有最终绑定就不写这些字段；hex 必须完整且 ≤8192 bytes，长度/hash/重新编码逐字节一致；unknown/tx-shaped 字段拒绝。
- `g2_live_shadow.rs` 在最终 `encode_exec_arb_n` 返回后立即调用既有 `mono_ns()`（Linux `clock_gettime(CLOCK_MONOTONIC)`），沿用启动时 `stage_a::current_boot_id()` 进入 `Signer.boot` 的既有 boot 值，再把字节和时间元数据交给现有有界 writer。hex 序列化在 writer 线程；没有热路径 I/O、网络、阻塞、重报价或无界队列。搜索、利润/税闸、TTL、模拟、签名/账本路径未改。
- `samples/T544-public-golden.json` 来自只读 T544 `replay_results.jsonl` / `official/TARGETS.jsonl`，source_line 130/131 的旧 journal 分别以 900/1252 bytes 精确 BOUND，calldata SHA 分别为 `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b`、`168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44`。完整 provenance 在 `T544-GOLDEN-PROVENANCE-T551.json`。
- `samples/T551-writer-offline-records.jsonl` 是生产共享 `FinalCalldataBinding` / `BoundedEventWriter` 的离线输出，SHA=`50db1ce99329d43d9a7e7a260d16ab3f76801e0bab6bf1a6d99bf2a343fc6c7c`。两条记录的完整 hex、原 hash/bytes、minProfit、maxBlock、deadline 和 plan projection 逐项精确一致，且含解码 `pool_key_hex` / `min_out_wei`。记录时间和 boot 明确标记 `LAB_REPLAY`，不能满足实时 sender freshness。
- Golden 测试覆盖 minProfit/maxBlock/deadline、方向、poolKey、minOut、金额、token 字段替换，奇数 hex、长度/hash 错误、cd0 替代、clock/boot 不明及 writer 故障隔离。`logs/offline-records-check2.stdout` rc=0；早期整对象相等断言因 writer 增加 decoder projection 字段而失败，修正后逐字段校验通过，旧失败日志保留。

## 构建与回归

- AMD `amd-mi50` `/data2/t551-v31e-real-clock-golden-completion-20261016T173029Z`：x86_64 release rc=0，`nice 10`、`-j2`、MemoryMax 4 GiB、swap 0、CPUQuota 200%、offline；二进制 SHA=`4bf0e9de959e14a8982ce176078351b4eea0cd4b80a46c677473d1d0d352428c6`。toolchain、stdout/rc 和拷贝二进制证据在 `amd-build/` 与 `logs/amd/remote-logs/`。
- Mac mini 外置卷既有 R044A Zig/musl pipeline：复用原 cargo-home、Zig wrappers 和共享 `CARGO_TARGET_DIR=/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target`，offline、`nice 10`、`-j2`。ARM `aarch64-unknown-linux-musl` release rc=0，`file` 为静态 ARM64；二进制 SHA=`e1ca6f389b0829adde1213297de73f8293bd4e52c1ebc9ebfcb62a09a20b8de6`。包 `mac-arm/package-final/SHA256SUMS` SHA=`5258c79ffdbe3d7d5069b2f4b8cbcc8494fe6cb392f51d39537687ca13ec6936`，2/2 项校验 OK。完整构建记录 `mac-arm/BUILD-RECORD-T551.json`、包 SHA 清单 `mac-arm/PACKAGE-SHA256.txt`。
- AMD 定向单测：T551 3 passed；`g2_contract` 14 passed；`g2_calldata` 15 passed，均 0 failed。
- 原 R2 v31d release loopback（短路径新根，端点仅 127.0.0.1/AF_UNIX）rc=0、ALLDONE、27 条 PASS 汇总、0 条 FAIL 汇总。原 v31/v31d 矩阵 rc=0、ALLDONE、105 条 PASS 汇总、0 条 FAIL 汇总，含 v31d F1–F3。strace 汇总是 loopback/AF_UNIX；submit_attempts=0，broadcast_count=0。两份完整 stdout/rc 和 harness 副本都已归档。
- 失败准备轮次保留且未计入通过：长路径触发 `UDS path exceeds Linux sockaddr_un limit`；首次短路径 harness 漏拷 `live_mock_v5.py`。补齐后 `loopback-r2-c.stdout` 和完整 `loopback-v31.stdout` 通过。回归测量中 search max 约 3.224 ms；原 harness 的 ≤12 ms bound 检查通过，未改时限或做优化。

## C2 接缝与后续门

`SENDER-SEAM-CONTRACT-T551.md`、`sender-seam-schema-t551.json` 和 `FUTURE-BASE-ARGV-T551.json` 说明原始 record 必须先 exact BOUND，再提取封闭九字段；必须同机同 boot 比较 `CLOCK_MONOTONIC`，LAB 样例拒绝。R4 的 `N_obs+1` 仍由 R4 负责，producer TTL 未改。请 C2 确认其真实 sender 读取路径、raw record 字段映射、时钟/boot 比较落点和原始 journal BOUND 结果。完成顺序仍为 C2 验收 → 一级审查 → 独立预检 → 一级单独批准重启。本交付仅交包，不部署、不启停影子；6h 当前运行未触碰。

外置共享 Cargo target 既有体积约 45 GiB（超过 T2 提示阈值 40 GiB）；本轮复用且未清理任何缓存或构建产物。

完整交付哈希索引：`EVIDENCE-SHA256SUMS-T551.txt`（343 项，不含该索引文件本身）。
