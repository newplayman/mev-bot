[BLOCKED] T369 Stage D v6：离线 runner 故障覆盖扩大，生产准入仍未满足
日期：2026-10-16。结果仅限本任务 ROOT/AMD_ROOT；负结论可接受、也可能是预期结果，未把缺项写成通过。
这不是资金放行、非作者 A 类审查或端到端 ACCEPT；集成状态 WAIT_V31B_ACCEPT。
dispatch.json 实际身份：codex / gpt-6-luna / xhigh / PID 69406。review.json 的复核者为作者自查、非独立 A 审。
ops/t2/cliq/ROLE_CN.md 未找到；本轮按已读 PROTOCOL_CN.md 与用户硬线执行。

基线与代码
冻源 MANIFEST SHA256=375269127eabe1d84d7c1aeeec705853d8ce0b8900dc721809cb892fb7852482；S Cargo.lock SHA256=ba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631。
S runtime SHA256=4318178eede9d83577fba0e12b5c1c15a291527609e4044b4f3d67a1e910c633；只叠已审 statfs `*const i8`→`c_char` 一行 ABI overlay，候选 SHA256=6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14。
候选 Cargo.lock SHA 等于 S 的上述 SHA；候选源码 540/540 与 AMD 副本比较 mismatch=0。完整 diff：gitdiff-v6.patch；API：interface-schema-v6.json。
四模块代码：token/candidate/key gate/零化 g2_stage_d.rs:49、165、188、213；intent create_new/单 fdatasync/只读不重发：356、434、505；TLS unarmed/连接/一次 write_all/ACK：573、592、678；receipt/gas：928；生产路径 fail-closed：1009。

实测（d3-111-claude，Intel Xeon E5-2686 v4；/data2=/dev/nvme2n1 ext4；非 AMD CPU、非实网）
release `cargo test --offline --locked --release -j2 ... --lib g2_stage_d::tests` rc=0，8/8 通过，原始结果 cmd-136-release-test-v6-run14.stdout/stderr。
真实 runner loopback 6/6 场景各 submit_count=1：403、500、Cloudflare、错 ID、错 hash、RPC error；403/Cloudflare 重开账本后仍 permanent stop。错根证书/错 SNI 在 HTTP request 前拒绝。
Stage A 已审 `shared_flock_ledger_caps_storm_and_permanent_stops` rc=0，1/1，cmd-140-release-stage-a-ledger-storm.stdout。先前错 filter 的 0/0 标 DEGENERATE，不计入总判。
1000 个 release 合成事件：candidate→submit_begin p50/p99=0.854256/1.313925ms；相对 1/2ms 目标余量=0.145744/0.686075ms，p99 相对 10ms 硬线余量=8.686075ms。
submit→假 ACK p50/p99=0.191256/0.279393ms；fdatasync p50/p99=0.291010/0.447409ms；synthetic 0600 key 热读 p50/p99=0.096363/0.153834ms，相对 0.2ms 界限余量=0.046166ms。
TLS handshake n=1，DEGENERATE 并排除总判；冷 key cache UNKNOWN；实网 RTT/生产盘 fdatasync UNKNOWN。远端 max RSS=586524KiB，对 4194304KiB 限额差=3607780KiB；nice10、-j2、虚拟内存上限4GiB。
3 组 req/resp/intent 抽核 ID=1/2/3 的 request/response ID、method、参数 SHA/64B、result hash、intent SHA、fdatasync_calls=1 全为 true，cmd-147-verify-v6-samples.stdout。
strace 1236 行、AF_INET=45、AF_INET6=0，目标集合仅 127.0.0.1；cmd-149-audit-v6-strace.stdout。

缺口与结论
A1：默认 unarmed 且只允许 loopback；idle-close 账本计数重建、heartbeat、真实 idle/RTT 未测；HTTP read/write deadline 未实现。
A2：production wallet/native-budget 路径固定；host submit ledger 无既审路径，构造器拒绝。跨进程钱包锁、跨 sender ledger、账本损坏/风暴、async duplicate nonce 未测；Stage A storm 只测同进程。
A3：本机 synthetic p99 有数值；CPU 非 AMD、ACK 假服务、生产存储未知，不代表实盘指标。
A4：只用 64B synthetic key 0600；冷 cache UNKNOWN。应用包装缓冲清零有实现，k256/TLS 内部副本未取证。
仍缺：expired cert、idle close、partial write、slow ACK、torn intent/fdatasync fail、SIGKILL 四切点各3次、跨进程 lock/ledger 故障。receipt null/reorg 已有小样本合同。
扫描在 v6 副本命中 7 处继承 `tempfile::tempdir`（路径见 v1 REPORT-T369.md）；未运行这些测试，原件未改。v6 nonce/环境路径夹具错误 rc=101 保留；最终 run-014 rc=0。
A5 窗口 2026-10-21T19:38:20Z；全验收 ETA UNKNOWN。若 2026-10-20T19:38:20Z 仍预计赶不上，须此前向一级升级，不缩验收、不自动延期。
剩余依赖：V31B ACCEPT、非作者 A 审、批准 route/auth/timeout/host-ledger、余下故障合同、AMD/生产盘测量、真实 key 与首连授权。真实 RTT/key/生产 fdatasync 均 UNKNOWN；未连官方服务、未真实签发/发送、未部署。
SHA：candidate-v6-source.sha256、input-sha256-manifest.jsonl、AMD-v6-test-fixtures-output.sha256、full-sha256-manifest-v2.jsonl；命令原 stdout/stderr/returncode 见 commands.jsonl 与 cmd-*.stdout/stderr。
