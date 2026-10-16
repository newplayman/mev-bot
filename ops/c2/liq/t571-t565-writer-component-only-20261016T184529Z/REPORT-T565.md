# T565 — T551 最终包 / 真实时钟 / 两历史 Golden 独立审计报告

## 一、 审查任务与身份隔离声明

- **任务编号**：T565（T551 独立审查交付）
- **受审任务**：T551（v3.1e 最小 unsigned calldata / producer real-time clock 接缝交付）
- **受审证据根**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t551-20261016T173029Z`
- **原作者身份**：luna（UUID: `01a14581-5449-7893-a54c-5565e43091a4`，已退出）
- **审计员身份**：独立审计员（agy2 / gemini-3.8-flash high 第 1 次，非原作者独审，独立执行）
- **审计环境**：Mac mini 外置盘（Darwin arm64）+ 远端 AMD 编译测试机（`amd-mi50`，Linux x86_64）
- **交付目标路径**：
  - ROOT: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t565-v31e-audit-20261016T182704Z/evidence-t565-20261016T182704Z`
  - controller: `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t565-t551-final-producer-independent-20261016T182704Z`
- **零操作红线遵守**：0 真实 key、0 签发、0 生产锁账本、0 feed/RPC 外连、0 生产启停、0 节点 ~/rh 操作、0 部署。

---

## 二、 基础哈希与关键不可变量校验（0 漂移）

对受审目标进行了逐项只读校验，所有权威基准 SHA256 均 100% 精确一致，无任何漂移：

| 项目 | 预期 SHA256 / 项数 | 实测结果 | 状态 |
| :--- | :--- | :--- | :--- |
| **源码清单** `source-manifest-t551.sha256` | `b97dbd9b0f9cebec2b6fe52d9e6ceb1cbe6bdcf0494309987f78f2f60047ad3d` (258 项) | 258/258 匹配，0 缺失，0 不匹配 | **PASS** |
| **证据清单** `EVIDENCE-SHA256SUMS-T551.txt` | `4dbe87ff1ef8e2e4b0a84dab6425e46d4ca022b3dbd10d5a965f9808a5f8dbf6` (343 项) | 343/343 匹配，0 缺失，0 不匹配 | **PASS** |
| **ARM 包清单** `mac-arm/package-final/SHA256SUMS` | `5258c79ffdbe3d7d5069b2f4b8cbcc8494fe6cb392f51d39537687ca13ec6936` (2 项) | 2/2 匹配 | **PASS** |
| **ARM 二进制** `g2-live-shadow` | `e1ca6f389b0829adde1213297de73f8293bd4e52c1ebc9ebfcb62a09a20b8de6` | ELF 64-bit LSB executable, ARM aarch64, musl 静态链接 stripped | **PASS** |
| **金钱原语** `rh_preexec/src/g2_stage_a_runtime.rs` | `6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14` | 精确匹配原语前缀 `6562f431`，逐字节未变 | **PASS** |
| **依赖锁定** `rh_preexec/Cargo.lock` | `8ae6f7c6f3c88a889e44a867dfce8bc12dbb5bff623a3cc1c373d7a7242c5140` | 精确匹配锁定前缀 `8ae6f7c6`，逐字节未变 | **PASS** |
| **编码器** `rh_preexec/src/g2_calldata.rs` | `52385b97f5db38f34baa1300f7b556fc063af73847c3e8ebf2b3012f5f6c9eca` | 精确匹配编码器前缀 `52385b97`，逐字节未变 | **PASS** |

---

## 三、 T535 暂态误编辑与恢复核验

作者在 `REPORT-T551.md` 中主动报告在实施 T551 时曾误向 T535 冻结 Mac 源（`g2_contract.rs` 与 `g2_live_shadow.rs`）写入补丁并随即反向恢复。针对该事件，本审计执行了深度独立只读复核：
1. **T535 源码清单核验**：`mac-arm/source-manifest-t535.sha256`（SHA: `fa813d67d47e4eb1bf4af466e1c5b76fac4200ae6e30a3e60e9ed2bd718da493`），其所列全部 **257 项源码 100% 匹配**，0 缺失，0 不匹配。
2. **T535 产物包核验**：`mac-arm/package-final/SHA256SUMS`（SHA: `27b78367cab172d4a7c690148996751b1876f6418e9de4cc7c652b89a2399460`），其所列全部 **7 项产物 100% 匹配**。
3. **事件定性**：原作者如实报告暂态写入事件，未隐瞒事实；独立审计确认旧源已完全恢复至原始 SHA，未残留污染，但该违规操作已作为受审事件载入本审计档案。

---

## 四、 源码改动与功能合并范围审查（v31d → T535 → T551）

遵循“T535 尚未独审，不能只看 T551 增量就冒整个 producer 已过”的原则，本审计完整复审了从 v31d 到 T551 的全部合并代码：
1. **源码改动边界**：
   - 相比 T535 基线（257 项），T551 仅改动 2 项源码（`rh_preexec/src/g2_contract.rs`、`rh_preexec/src/bin/g2_live_shadow.rs`），新增 1 项 fixture（`rh_preexec/tests/fixtures/t551_public_golden.json`）。
   - 相比 v31d 基线，合并增量仅为只读 calldata 绑定结构 `FinalCalldataBinding`、有界异步写入器 `BoundedEventWriter`、以及实时时钟元数据注入。
2. **业务逻辑不变性**：
   - **搜索算法**：`g2_live_shadow.rs` 中 candidate 生成与图搜索逻辑未改动。
   - **报价与税闸**：`rh_quote`（v2_fee_table、resolve_v2_fee_quote）未改动。
   - **利润/时效/限额**：`min_profit`、`max_block_slack`、`deadline` 设定逻辑未改动。
   - **签发与账本**：`signer.shadow` 模式未改动，无真实私钥加载，无生产账本写入。

---

## 五、 真实时钟捕获与写入器安全性审查

1. **CLOCK_MONOTONIC 捕获点**：
   - 在 `rh_preexec/src/bin/g2_live_shadow.rs` 中，`let cd = g2_calldata::encode_exec_arb_n(...)` 执行完毕后，紧随调用 `let constructed_mono_ns = mono_ns();`。该函数底层直接通过 `unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts); }` 捕获真实的 Linux 纳秒时钟，严禁以 mtime、读取时刻或早期 cd0 代替。
2. **Boot ID 权威来源**：
   - Boot 标识源于 `stage_a::current_boot_id()`（读取 `/proc/sys/kernel/random/boot_id`），保存在 `Signer.boot` 中，并严格沿用传入 `FinalCalldataRecord`。
3. **字段封闭与安全防御**：
   - `UnsignedFinalCalldata` 标注 `#[serde(deny_unknown_fields)]`，严格限定为封闭 9 字段，拒绝任何 `tx_object`、私钥、签名或环境对象。
   - `calldata_hex` 必须带有 `0x` 前缀，偶数长度，最大长度限制 `<= 8192` 字节，且 SHA256 必须与解码字节完全一致。
   - `validate_sender_eligible()` 明确要求 `clock_basis == "linux:CLOCK_MONOTONIC"` 且 boot_id 符合 Linux 36 字符 UUID。若为 `LAB_REPLAY` 则显式返回 `CLOCK_BASIS_NOT_LIVE`，严禁直接投递生产 sender。
4. **有界异步与 Failclosed 边界**：
   - `BoundedEventWriter` 采用容量为 1 的 `sync_channel(1)`，由独立线程执行 JSON 序列化与文件刷新。热路径 `try_send` 遇满或断开时仅累加原子计数器，绝不阻塞热路径，零新增阻塞 IO。
   - 若 `final_calldata` 为空、或 `append_final_calldata` 校验失败，写入器累加 `invalid` 并 `continue` 丢弃，具备严格的 failclosed 容错边界。

---

## 六、 两历史 Golden 样本与 Writer 产物逐字段对照

针对 T544 真实样本 130（900 字节）与 131（1252 字节），本审计进行了逐字段、逐字节与重新编码对照：

| 校验字段 | 样本 130 (Line 130) | 样本 131 (Line 131) | 对照状态 |
| :--- | :--- | :--- | :--- |
| **原始 Calldata 字节数** | 900 字节 | 1252 字节 | **100% 匹配** |
| **原始 Calldata SHA256** | `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b` | `168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44` | **100% 匹配** |
| **Token Quote** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH) | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH) | **100% 匹配** |
| **Amount In (wei)** | `30564933383054974` | `8407771452681110` | **100% 匹配** |
| **Min Profit (wei)** | `14373384492287` | `23965914524855` | **100% 匹配** |
| **Deadline** | `1792166046` | `1792166051` | **100% 匹配** |
| **Max Block Number** | `90199819` | `90199868` | **100% 匹配** |
| **Leg 数量与 Venue** | 2 腿 (V3 -> V3) | 3 腿 (V3 -> V3 -> V2) | **100% 匹配** |
| **Pool / Token / 方向** | 全部 pool/token 地址、direction、min_out 逐项一致 | 全部 pool/token 地址、direction、min_out 逐项一致 | **100% 匹配** |
| **重新 ABI 编码结果** | `encode_exec_arb_n(...)` == 原始 900 字节 | `encode_exec_arb_n(...)` == 原始 1252 字节 | **逐字节相同** |
| **Writer 输出文件** | `samples/T551-writer-offline-records.jsonl` (SHA: `50db1ce99329d43d9a7e7a260d16ab3f76801e0bab6bf1a6d99bf2a343fc6c7c`) | **校验通过** |
| **LAB_REPLAY 隔离标记** | `clock_basis`: `LAB_REPLAY/linux:CLOCK_MONOTONIC`, `producer_boot_id`: `LAB-REPLAY`，明确不可用于实时 sender | **符合安全规范** |

---

## 七、 冻结测试二进制复跑与回归核验

1. **测试二进制实跑**：
   - 采用 AMD 机器上冻结已构建的测试二进制：`/data2/t551-v31e-real-clock-golden-completion-20261016T173029Z/target/debug/deps/rh_preexec-7dc05761862fea3e`（SHA: `6369ca3d2aeddfe081552dbcceb6444829933db8421a9127c8817d7f7a0a6edc`）。
   - 运行环境：`nice 10`，`strace -f -e trace=network` 监控网络调用。
   - 运行目录：保留测试专用目录 `/data2/t565-audit-test-run-20261016T182704Z`，零自动清理。
   - 实跑测试项：
     - `t551_plan_field_substitutions_fail_frozen_byte_binding` -> **ok**（篡改防御）
     - `t551_two_t544_bound_goldens_reencode_and_writer_emit_lab_records` -> **ok**（golden 回放与 writer 发射）
     - `t551_unknown_clock_basis_or_boot_is_rejected` -> **ok**（时钟与 boot 校验拦截）
     - `bounded_writer_failure_does_not_change_would_send_decision` -> **ok**（写入故障隔离）
     - `bounded_writer_queue_drop_does_not_change_would_send_decision` -> **ok**（队列满丢弃隔离）
   - **退出码**：`rc=0`，**全部 PASS**。
   - **网络系统调用监控**：`strace_network.log` 记录中除进程退出外，**网络系统调用数为 0，零外连证据**。
2. **全套回归日志摘要核验**：
   - 32 项单测原日志：`g2-calldata-regression.stdout` (15 passed), `g2-contract-regression.stdout` (14 passed), `t551-libtest*.stdout` (3 passed) -> 共 32 passed, 0 failed。
   - 27 项 R2 回环原日志：`loopback-r2-c.stdout` -> ALLDONE, 27 passed, rc=0。
   - 105 项完整矩阵回环原日志：`loopback-v31.stdout` -> ALLDONE, 105 passed (含 v31d F1–F3), rc=0。

---

## 八、 R4 实际接缝字段对照与下游缺口分析

基于只读审阅 R4 candidate（`REQUEST.json` 引用的 `candidate-r4-two-attempt-native-anchor-t545-20261016T170942Z`）：
1. **Producer 原始记录**：T551 输出了包含 `would_send` 封闭 9 字段的标准 JSONL。
2. **exactBOUND 真实调用点**：当前 R4 在 `frozen_bridge_binding.py:132` 仍调用内部 Python `frozen_bridge.build()` 尝试重构 calldata，尚未落地直接摄入并校验 producer 最终 `calldata_hex`。
3. **mono/boot 300ms 门禁**：当前 R4 原件（`arb_candidate.py` / `arb_runtime_adapter.py`）仅在内部循环中使用 `time.monotonic()` 控 sleep 间隔，**尚未实现读取 `calldata_constructed_mono_ns` 与本机时钟计算 300ms 新鲜度，亦未实现对 `producer_boot_id` 与本机 boot 的比对**。
4. **N_obs+1 责任归属**：R4 在 `bind_sender_record_tightened` 中通过就地替换 ABI word 来收紧 `maxBlock`，属于下游 sender 的本轮收口职责。
5. **全腿纯 V3 范围限制**：在 `REQUEST.json` 中明确声明第一批只发送纯 V3 路由（`ALL_LEGS_VENUE_3`），由 sender 侧契约负责拦截过滤；producer 的多腿研究（包含 V2）保持正常生成，不人为减少研究人口。
6. **裁决原则遵守**：下游 R4 契约未落地是当前事实；不得修改 R4、不得因 downstream 缺口而机械 REJECT producer 代码，亦不得宣称 producer 通过等于 sender ready。

---

## 九、 审计结论与实物索引

1. **组件审计结论**：**ACCEPT**（T551 作为独立 producer 组件，代码、时钟、有界 writer、ABI 绑定完全合规）。
2. **端到端发布状态**：**HOLD / NOT SENDER-READY**（必须等待下游 R4 契约落地、一级全面审查、实盘预检以及单独重启批准后方可上线）。
3. **实物凭证清单**：
   - `review.json`: 结构化审计决策收据
   - `SEAM-CROSS-CHECK-T565.json`: R4 接缝字段对照表
   - `GOLDEN-COMPARISON-T565.json`: 两套 Golden 逐字段对比与编码验证收据
   - `test-rerun-evidence/`: AMD 冻结二进制复跑的真实 stdout、rc、strace 日志与生成记录
   - `EVIDENCE-SHA256SUMS-T565.txt`: 本次交付物全哈希清单
