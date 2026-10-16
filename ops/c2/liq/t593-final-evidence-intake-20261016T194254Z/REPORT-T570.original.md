[DONE] T570

# T570 生产 FULLEXEC0 nodestate 完整公开记录接线

## 结论

按 T1K 的窄范围完成 T551 冻结源上的 NODESTATE 输出接线。新 AMD x86_64 release 与 Mac 外置盘 aarch64 musl 静态包均已构建、校验并保全；本任务没有部署、启停服务或改生产运行配置。

`NODESTATE_WOULD_SEND` 现在沿 `nodestate-events.jsonl` 的容量 1 非阻塞队列写入完整 unsigned calldata。字段来自同一 `FinalCalldataBinding` 和既有最终构造时刻：`calldata_hex`、原 SHA/bytes、`max_block_number`、`deadline`、`min_profit_wei`、`calldata_constructed_mono_ns`、`producer_boot_id`、`clock_basis`。只接受 `path=nodestate` 的最终事件；坏路径、缺 payload、坏 SHA/长度与时钟身份不合的记录拒绝追加。序列化留在 writer 线程，写失败或队列满不改变决定，并通过 writer 计数留痕。

## 基线与源码差异

- 已读取 T1K blocker 原件，SHA-256 `e2c6a3f8d27ce0ccbcaded014d80137a25472ab094317f7cdcefa68785b41eac`；T551 的 258 项冻结源 manifest `b97dbd9b…47ad3d` 与原 ARM 包逐项核验后，才建立新 T570 源副本及基线收据。
- [BASELINE-RECEIPT-T570.json](../../evidence-t570-20261016T184234Z/baseline/BASELINE-RECEIPT-T570.json) SHA-256 `f217ee139128cc1f41460613b7bc3b3d316e0ae3d74b1530303aaa02a82534e6`。T551/T535/v3.1d 原源、包和报告均保持只读；T565 旧组件 ACCEPT 未用作旧包重启许可。
- 新源 manifest 为 258 项，SHA-256 `019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306`；逐项校验 258/258。与 T551 相比仅 `rh_preexec/src/g2_contract.rs`、`rh_preexec/src/bin/g2_live_shadow.rs` 两文件变更，256 项不变，0 新增、0 删除。详见 [T570-SOURCE-DELTA.json](../../evidence-t570-20261016T184234Z/source/T570-SOURCE-DELTA.json)。
- 未改 calldata encoder `52385b97…c9eca`、stage-A 原语 `6562f431…72b14`、Cargo.toml `352dace0…2bdf`、Cargo.lock `8ae6f7c6…5140`。未改搜索、报价、税闸、费用、额度、利润、TTL、签名/钱段、依赖、R4、bridge 或账本路径。

## CLI 与回归证据

- 新 AMD release 二进制在本机 mock relay、node WS、RPC 上以 nodestate receipts 与 `FULLEXEC0` 跑真实 CLI 闭环；仅使用 `test_fake_exec_sim` 和合成 signer。184 个 feed frames；决定 36 `NODESTATE_WOULD_SEND`、99 `NODESTATE_FAIL_CLOSED_PRE_SIGN`、49 `NODESTATE_UNKNOWN`。events 文件持久化 36/36 条 would-send 与 99 条 fail-closed、46 条 unknown；另 3 条 unknown 因有界队列满而 drop。writer 计数为 181 written / 3 dropped / 0 invalid / 0 failed，summary 与落盘计数一致。
- 离线 verifier 为 PASS：36/36 正例的完整 hex 长度与 SHA 匹配，并与同条 journal 逐一同 SHA；boot ID 与当前 AMD Linux 相同，clock basis 为 `linux:CLOCK_MONOTONIC`，构造 mono 取原时刻且顺序有效。`submit_attempts=0`、`broadcast_count=0`；strace 仅有 `127.0.0.1` 和 AF_UNIX。CLI 全记录位于 `evidence-t570-20261016T184234Z/cli/`。
- `cargo test --lib g2_contract::`：16 passed、0 failed，覆盖 NODESTATE writer 接线、无 payload/错 path、calldata 字段绑定与拒绝、非 live clock 拒绝，以及 writer 队列/磁盘失败不改变决定。
- T551 原 R2 与 v3.1/v3.1d loopback 回归已在 AMD 新 ROOT 运行，所有模拟 relay/RPC/node WS 均 loopback。`v31-regression` rc=0、105 条 PASS、0 条 FAIL/Traceback，覆盖 B0/C1–C5/D1–D3/E1–E4/F1–F3；FULLEXEC0、offset、故障回退、税闸与 512/1024 hot-pool cap 均通过。R2 receipts/FULLEXEC0 与 ALL 模式、拒绝类检查见 `logs/amd/r2-regression-b.stdout`；长路径导致 R1/R6 UDS 超限后，以短 run 名分别重跑，R1 与 R6 均 PASS，原 strace 已归档。
- 失败尝试没有覆盖或删除：第一次 R2 是脚本执行位/目录前置缺失，脚本自身未检查子命令失败；第二次 R2 的 R1/R6 因 UDS 路径过长未通过；一次短 R1 包装命令因 quoting 错误退出 2。相关原 stdout/rc 均保留在 `logs/amd/`，不作为通过证据；通过证据是后续短路径 R1/R6 与完整 v31 矩阵。

## 构建与包

- AMD `/data2` release：`nice -n 10`、`-j2`、offline，4 GiB MemoryMax、2 CPU quota；rc=0。x86_64 动态 ELF SHA-256 `42435c6e0234e96597811f916d86949423410f9b5beec1504e471cfe3e0e621f`。
- Mac ARM：使用已有 R044A Zig/musl linker、原 CARGO_HOME 和共享外置 `CARGO_TARGET_DIR`，offline、`-j2`、nice 10；没有复制 registry。rc=0，aarch64 静态 ELF SHA-256 `8b4ee0279baadb4ee4fb8a4bbb701892123b1592b138992253dabed6fd8c1fd1`。
- 两个新包的 `SHA256SUMS` 均 rc=0。x86 包 SHA256SUMS 文件 SHA `9aabdcbb41185c38f41420aafac4a2c5e998d96267f8311444ddc6e4de97b86e`；ARM 包 SHA256SUMS 文件 SHA `947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd`。权威 ARM build record 为 `build/MAC-ARM-BUILD-RECORD-T570-AUTHORITATIVE.json`；另保留并标注了早期 build record 内 `zig_cc_sha256` 的转录更正。
- Mac 共享 cargo target 观测约 45 GiB（超过 40 GiB 通知线）；构建后外置卷可用空间约 336 GiB。未清理缓存。

## 交付边界

真实 CLI 仅用 loopback mock 与合成 signer；没有读取真实凭据、使用生产 RPC/feed、签发/广播、生产钱包锁/生产账本写、生产服务启停或节点操作。`NODESTATE1` 现有 launch 配置未改；本次以 `--node-ws-url` 启用 nodestate、`--nodestate-read-mode receipts`、`--fullexec=0` 验证 producer 输出。sender exact BOUND、R4 收紧及签名/账本接缝不在本次 producer 改动中。交付包后仍需 C2 验收、T1K 审核、实机预检，再由一级单独批准重启；本任务不生成或执行生产启动 argv。

完整 326 项 evidence manifest：`evidence-t570-20261016T184234Z/T570-EVIDENCE-MANIFEST.sha256`，SHA-256 `a0cc87692f74e4a56974db6b2c30b76de507101a94b178bdc9dcbd5ff034fc93`，独立复核 326 项、0 mismatches。

## NODESTATE1 运行配置说明

T570 源码未定义名为 `NODESTATE1` 的 CLI 参数或源内开关；本机回环通过 `--node-ws-url` 启用 nodestate，并验证 `--nodestate-read-mode receipts` 与 `--fullexec=0`。若 `NODESTATE1` 是部署侧 launch 配置，它仍需由后续预检确认，本任务未读取或改写该配置。

## 可点击附件路径与 AMD 包校验补记

本报告内反引号路径按工作树根目录解释；以下链接可直接打开：

- [基线收据](../../../evidence-t570-20261016T184234Z/baseline/BASELINE-RECEIPT-T570.json)
- [T570 源码差异](../../../evidence-t570-20261016T184234Z/source/T570-SOURCE-DELTA.json) · [258 项源码 manifest](../../../evidence-t570-20261016T184234Z/source/source-manifest-t570.sha256)
- [AMD x86_64 包](../../../evidence-t570-20261016T184234Z/package-x86_64/) · [Mac aarch64 包](../../../evidence-t570-20261016T184234Z/mac-arm/package-final/)
- [CLI run record](../../../evidence-t570-20261016T184234Z/cli/run-record.json) · [v2 verifier](../../../evidence-t570-20261016T184234Z/cli/verification-v2.json)
- [AMD 回归 stdout/rc 与 strace](../../../evidence-t570-20261016T184234Z/logs/amd/)
- [326 项 evidence manifest](../../../evidence-t570-20261016T184234Z/T570-EVIDENCE-MANIFEST.sha256)

AMD 新包目录 `/data2/t570-nodestate-real-output-narrow-20261016T184234Z/package/` 也已补齐 `SOURCE-MANIFEST.sha256` 与 `SHA256SUMS`；远端 SHA256SUMS 文件 SHA 为 `06a04e52264c8edf9396d26034f1285cb9d911b17f733e43383dd2ddd667cedd`，远端 `sha256sum -c` 两项均 OK。

## 绝对路径附件

- [T570 evidence 根目录](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z>)
- [AMD BUILD RECORD](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z/build/AMD-BUILD-RECORD-T570.json>)
- [ARM authoritative BUILD RECORD](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z/build/MAC-ARM-BUILD-RECORD-T570-AUTHORITATIVE.json>)
- [Preflight checklist](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z/build/T570-PREFLIGHT.md>)
- [unsigned nodestate CLI events](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z/cli/nodestate-events.jsonl>)
- [T570 full evidence SHA manifest](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z/T570-EVIDENCE-MANIFEST.sha256>)
