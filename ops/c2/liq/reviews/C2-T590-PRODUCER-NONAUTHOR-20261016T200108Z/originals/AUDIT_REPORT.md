# T590 T570实际NODESTATE最终冻源+ARM包非作者审报告

- **受审作者原件根目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z`
- **本单独立审计工作根目录 (ROOT)**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t590-t570-nodestate-final-audit-20261016T193258Z/evidence-t590-20261016T193258Z`
- **审计角色**：非作者独立首轮终审 (Independent Non-Author Audit)
- **审查判定**：**ACCEPT**（受审组件范围内通过）
- **权限与边界声明**：**本单不能批准生产重启**。总源 A 类审、生产实机预检、生产机部署与一级重启仍属下游独立流程，本角色不越权代为签发生产部署授权。

---

## 一、三项 Pin 强校验结论与启动前置检查

本单依照指令，严格在 T570 原作者工作结束且三项 Pin 100% 吻合时启动：

| Pin 项名称 | 预期 SHA-256 | 实际 SHA-256 | 校验结果 |
| :--- | :--- | :--- | :--- |
| **mac-arm/package-final/g2-live-shadow** | `8b4ee0279baadb4ee4fb8a4bbb701892123b1592b138992253dabed6fd8c1fd1` | `8b4ee0279baadb4ee4fb8a4bbb701892123b1592b138992253dabed6fd8c1fd1` | **MATCH (一致)** |
| **SOURCE-MANIFEST.sha256** | `019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306` | `019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306` | **MATCH (一致)** |
| **SHA256SUMS** | `947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd` | `947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd` | **MATCH (一致)** |

- **二进制文件架构属性**：`ELF 64-bit LSB executable, ARM aarch64, version 1 (SYSV), statically linked, stripped`，确系真实 aarch64 静态链接剥离符号的 ELF 二进制。

---

## 二、全源清单逐文件对比与 Narrow Diff 深度核验（项 1）

### 1. 全量源文件 SHA 对比
对比受审源码工作区 `source/worktree`（258 个源文件）与基线清单（`T551-source-manifest.sha256`, SHA `b97dbd9b0f9cebec2b6fe52d9e6ceb1cbe6bdcf0494309987f78f2f60047ad3d`）：
- **全量文件数**：258 个
- **未修改文件**：256 个（全量哈希与基线完全相同）
- **新增 / 删除文件**：0 / 0
- **依赖与安全基准**：`Cargo.lock`、`Cargo.toml`、搜索报价税率、minOut、minProfit、TTL 上限及网络边界未发生任何改动。

### 2. 确认 T1K `e2c6a3f8` 原缺陷修复情况
- **原缺陷定位**：在 T551（审查报告 `T1K-T551-NODESTATE-BLOCKER.md`）中，`g2_live_shadow.rs` 的生产 `FULLEXEC=0` 路径下，`NsCtx.events` 仍使用同步阻塞的 `std::io::BufWriter`；`ns_write` 仅写入基本字段，未将执行管线产出的 `po.final_calldata` 消费并传递给输出；`g2_contract.rs` 仅识别 `SHADOW_WOULD_SEND` 为需附加完整字段的事件，导致生产 `NODESTATE=1` 运行下输出的 `NODESTATE_WOULD_SEND` 丢失 `calldata_hex`、真实时钟和 boot 等字段。
- **T570 修复审查 (File:Line)**：
  1. `rh_preexec/src/bin/g2_live_shadow.rs:327-328`：`NsCtx` 内部字段 `events: BufWriter<File>` 替换为非阻塞有界队列 `events_writer: BoundedEventWriter`。
  2. `rh_preexec/src/bin/g2_live_shadow.rs:331`：`ns_write` 增加 `final_calldata: Option<FinalCalldataRecord>` 参数，转调 `events_writer.try_record`。
  3. `rh_preexec/src/bin/g2_live_shadow.rs:398-406`：在 `NODESTATE_WOULD_SEND` 决策分支中，取出 `po.final_calldata`，构造完整的 `FinalCalldataRecord`（填入 `binding`、`calldata_constructed_mono_ns`、`producer_boot_id`、`clock_basis: LIVE_CLOCK_BASIS`），通过 `ns_write` 发送给后台写入器。
  4. `rh_preexec/src/bin/g2_live_shadow.rs:1288-1296, 1334-1347`：正确初始化 `BoundedEventWriter` 并在进程退出时 join 收集写入器统计，注入 `summary.json` 中的 `nodestate_record_writers`。
  5. `rh_preexec/src/g2_contract.rs:114-128`：后台写入 worker 支持 `NODESTATE_WOULD_SEND`（且要求 `record["path"] == "nodestate"`），在存在有效 payload 时调用 `append_final_calldata` 填充 9 个关键字段。
  6. 数据记录全程保持公开未签（unsigned），无私钥或 rawtx 签名落盘。

### 3. 构建与编译留证
- 构建脚本 `mac-arm/build-t570.sh` 声明 `--offline --locked`，采用本地 Zig 交叉编译工具链（`r040-zig-linker.sh` + `zig-cc.sh` + `zig-ar.sh`），未联网下载任何依赖。
- 完整编译日志 `logs/mac-arm-build.stdout` 结尾包含 `Finished release profile [optimized] target(s) in 20.76s`，且独立记录的实际退出码文件 `logs/mac-arm-build.rc` 为 `0`。

---

## 三、CLI 16 原件与快照清单核对（项 2）

对比本仓快照清单 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t580-t570-cli002-raw-snapshot-20261016T190809Z/SNAPSHOT-MANIFEST.json`：
- **受审文件数**：16 个（14 个位于 `cli/`，2 个位于 `harness/`）。
- **核验结果**：16 个文件逐文件 SHA-256 及字节数 100% 匹配快照记录，来源一致。
- **`verification-v2.rc` 格式核定**：实际内容为 3 字节 `b'0\\n'`（字面量转义字符串），实际代表成功返回码 0，绝非返回码 3。
- **初版 v1 counts 统计口径说明**：旧版 `verify_nodestate_record.py` 误将全部落盘写入事件（181）与正向候选事件（36）进行相等性断言，导致误判；v2 版本纠正了统计口径，分别校验 positive 事件 0 丢失、全量落盘数与 writer 统计一致、决策总数账目闭合，未更改 runtime 搜索或破坏丢弃保护逻辑，不将总 drop 必须为 0 错误上升为准入红线。

---

## 四、181 运行事件与 36 WOULD_SEND 深度解析（项 3）

对原件 `cli/nodestate-events.jsonl`、`cli/nodestate-would-send-journal.jsonl`、`cli/summary.json`、`cli/strace-network.txt` 进行全量解析：

1. **事件分类与落盘分布**：
   - 全量落盘事件：**181** 条
   - `NODESTATE_UNKNOWN`：**46** 条
   - `NODESTATE_FAIL_CLOSED_PRE_SIGN`：**99** 条
   - `NODESTATE_WOULD_SEND`：**36** 条
2. **丢弃账目与队列保护 (Drop Accounting)**：
   - `summary.json` 中决策生成事件期望：UNKNOWN 49，FAIL_CLOSED 99，WOULD_SEND 36，总数 184。
   - 写入器 `nodestate_record_writers` 统计：`written: 181, dropped: 3, invalid: 0, failed: 0`。
   - 丢失差额：UNKNOWN 49 - 46 = 3 条；FAIL_CLOSED 差额 0；WOULD_SEND 差额 0。
   - 证明：**有界队列丢弃的 3 个事件全为 UNKNOWN，36 个 WOULD_SEND 候选事件全部完整落盘，候选 drop 为 0**。
3. **36 条 NODESTATE_WOULD_SEND 逐项审计**：
   - 9 项关键字段全量具备：`calldata_hex`, `calldata_sha256`, `calldata_bytes`, `max_block_number`, `deadline`, `min_profit_wei`, `calldata_constructed_mono_ns`, `producer_boot_id`, `clock_basis`。
   - 尺寸与哈希：`len(raw_bytes) == calldata_bytes` 且 `sha256(raw_bytes) == calldata_sha256` 100% 匹配。
   - 真实环境与时钟：`producer_boot_id` 统一为真实 Linux 节点 boot ID `00916f63-efcb-478c-8752-09755915e936`（非 LAB-REPLAY）；`clock_basis` 均为 `linux:CLOCK_MONOTONIC`；构造时间满足严格单调性 `head_recv_mono_ns <= calldata_constructed_mono_ns <= end_mono_ns`。
   - Journal 多重集比对：36 个 WOULD_SEND 事件的 `(block, calldata_sha256)` 及 `signed_tx_sha256` 与 `nodestate-would-send-journal.jsonl` 中的 36 条记录形成严格 1:1 双射匹配。
   - 搜索与调度参数：所有 36 条的 `max_block_number` 严格符合 `block + 8`；`min_profit_wei` 大于 0。
   - 发送控制：`submit_attempts = 0`，`broadcast_count = 0`，零实际对外广播。
4. **网络与安全隔离**：
   - `strace-network.txt` 解析显示 traced PIDs 包含 `[1914193, 1914194, 1914202, 1914204, 1914206, 1914207]`。
   - 仅包含 `127.0.0.1` 本地回环地址，无外部 IP 连接，未触碰生产端口（8547 / 8548 / 9642），无任何密钥或网络连接泄露。
5. **Golden Fixtures 政策**：
   - `golden130_or131_used_as_live_control: false`。第二条 golden 包含 V2 路径，明确仅作为历史回归用例，不作为纯 V3 实时准入依据。

---

## 五、离线独立校验与负例测试（项 4）

在独立保留的工作根目录 `evidence-t590-20261016T193258Z` 中编写并运行离线验证器 `verify_offline.py`，未修改、覆写任何作者目录原件：

1. **正例基准测试 (Positive Baseline)**：
   - 运行针对原始 CLI 数据的 14 项完整规则检验：
   - **结果**：14 项检查全 PASS，状态 `PASS`，退出码 `0`。输出留存至 `cli/audit-verification-pass.json`。
2. **反例 1：篡改 Payload Hex (Tampered Calldata Hex)**：
   - 路径：`negative-tests/neg1_tampered_hex`
   - 行为：修改首个 WOULD_SEND 事件中 `calldata_hex` 的末位字符，制造 hex 与 sha256 不一致。
   - **结果**：验证器正确拦截，`hex_len_sha256_match: False`，返回状态 `FAIL`，实际退出码 `1`。
3. **反例 2：破坏 Journal 双射与构造单调时序 (Broken Journal & Timing)**：
   - 路径：`negative-tests/neg2_broken_journal_timing`
   - 行为：从 journal 中删除 1 条记录（35 vs 36），并将某条 WOULD_SEND 的 `calldata_constructed_mono_ns` 篡改为 0。
   - **结果**：验证器正确拦截，`journal_sha_match_one_to_one: False` 且 `construction_time_is_original_and_ordered: False`，返回状态 `FAIL`，实际退出码 `1`。

---

## 六、审查结论与留证清单（项 5）

1. **审查裁定**：**ACCEPT**（针对受审组件范围：`rh_preexec` 静态 aarch64 `g2-live-shadow`、修复后的 NODESTATE receipts 消费通道及有界异步写入器）。
2. **生产重启与上线限制声明**：
   > **本单不能批准生产重启**。
   > 本裁定属于第一轮非作者独立组件审查，确认 T570 修复符合规格且原件真实无伪。后续进入生产机前，仍需执行：总源 A 类审、生产实机只读预检、生产机部署与一级重启独立审批流程。
3. **产物留存位置**：
   - 最终二进制定位：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z/mac-arm/package-final/g2-live-shadow`
   - 审查元数据：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t590-t570-nodestate-final-audit-20261016T193258Z/evidence-t590-20261016T193258Z/review.json`
   - 审计报告：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t590-t570-nodestate-final-audit-20261016T193258Z/evidence-t590-20261016T193258Z/AUDIT_REPORT.md`
   - 全量留证哈希清单：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t590-t570-nodestate-final-audit-20261016T193258Z/evidence-t590-20261016T193258Z/T590-MANIFEST.sha256`
