[DONE] T526 工具与受限后台批次已交付；20 条验证仍在后台进行

## 交付状态（2026-10-16 16:51 UTC 采样）

- 正式批次已在 AMD `/data2` 受限启动，systemd scope `t526-posthoc-batch-v7-20261017T000700Z.scope` 仍为 `active`。wrapper PID `1170393`，当前 Rust replay PID `1170396`；argv、PID 和 scope 证据见 `logs/batch-v7.argv.json`、`logs/batch-v7.pid`、`logs/batch-v7.cgroup.json`。模型已停止等待整批结束。
- 当次状态：冻结分母 20，replay 已记录 2 条，均 exact `BOUND`；eth_call/cd0 仿真 0 条，14/20 门槛尚未达到。正在顺序重放 source line 132。精确结果以 AMD `out/replay_results.jsonl` 和追加式 `accounting.jsonl` 为准。
- 资源：scope `MemoryMax=4294967296`、swap 上限 0；采样时内存约 36.5 MB。进程实际 nice=19（不高于 nice 10 的负载优先级）。Rust runner 同时设 `RLIMIT_AS=4294967296`。

## 冻结人口与证据

- 只使用启动快照的 WOULD-SEND 研究日志：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t442-v31d-live-20261016T095818Z/WOULD-SEND-RESEARCH-ONLY.jsonl`，全文件 920,071 B，SHA-256 `2a95b18eda671519db9a40196ee731f67c92c126ff6e85ae3caaa58800e921ce`。冻结物理行 130–149，按原序及三元 identity `(block_hash, calldata_sha256, event_UTC)` 保留，事件时间 15:53:06.624Z–16:16:04.203Z；20/20 行 READY、UNKNOWN 0、identity 重复 0。
- 人口文件 `official/POPULATION.jsonl`：35,651 B，SHA-256 `709eb8005a51452dc3c9ec106481214355f287182bef6a6487628855a83ec561`；目标文件 `official/TARGETS.jsonl`：32,392 B，SHA-256 `a0926021b071af3f966e96a06f13e9b448bb835df81a419f6bc7748e6b593d33`。输入清单为 `official/SOURCE-MANIFEST.json`（SHA `d42b134d5ac6db5aefd3b5ef9a7092e9021b6d53f9ef20e61b52f7d305d5de57`）。
- 已独立复核的 exact BOUND：line 130 / block 90199811，900 B，SHA `98caa9b444571654e290272534ae6e60afa3f07831916a1378d813321c998f2b`；line 131 / block 90199860，1,252 B，SHA `168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44`。两条重算 SHA/长度与 journal 字节完全相同，审计 stdout 在 `logs/bound-audit-v2-v7.stdout`。
- 模拟阶段尚未开始，尚无 eth_call 成功、gas、basefee 或净额结果；未把 UNKNOWN 填成 0，也未声称达到 14/20。批次结束或达到门槛后，仿真器会追加结果，并由 `checkpoint/first14-milestone.json` 记录门槛时刻。

## 预算、RPC 与失败续采

- T511 carry 已验证：logical 704、raw seq 81、payload 521,110 B，原账 SHA `423c44dce265d0fb273f51c3b785cc445c122f477163683de95719868625f81a`。
- 首次运行中，套接字拦截器只识别 AF_INET，误拒绝了 reqwest 使用的 IPv4-mapped IPv6。两次 `eth_chainId` 传输失败完整计入账本：id 705–706、seq 82–83，各自 request raw 61 B，未收到响应；未连到 RPC 服务。旧 scope 已停止、失败原件保留。v5 guard 的映射地址测试通过后，v7 从 logical 706、raw seq 83、payload 521,232 B 续跑，下一 id/seq 为 707/84，没有覆盖或重发旧 raw。
- 16:51 UTC 采样累计 logical 1,044、raw seq 421、payload 670,357 B；包含 carry 和所有失败。全局上限固定 25,000 logical / 256 MiB，单响应 16 MiB，代码请求间隔 350 ms；预算无可调 override。每次请求及响应 raw 独立建文件，账本只追加。
- 唯一网络目标 `192.168.3.111:8547`。AMD `enp5s0` 对应地址和本机路由已验证；8547 精确监听只读 Nitro RPC。未连 Ohio、官方 RPC/feed 或生产钱包/服务。白名单允许该地址的 AF_INET 与 IPv4-mapped AF_INET6，仅该 IP/端口；其余目的地和普通 loopback 在 connect 前拒绝。
- 每个 replay 目标前检查 `eth_chainId=4663`、`eth_syncing=false`、最新块延迟；异常暂停 60 秒、需连续两次正常恢复，15 分钟健康失败退出。v7 健康日志显示正常后进入 line 130–132。

## 构建与安全测试

- Rust 在 AMD `/data2` 离线构建，Cargo `--jobs 2`，systemd scope 内存上限 4 GiB、swap 0、nice 10 命令；build rc=0。二进制 6,360,696 B，SHA-256 `e2528c0bd26a6f5c73425991ec433a9d926cab3e32a4687f692a4f5454f0f19a`。构建清单 `logs/amd-build-v4.manifest.json`，编译 stdout/stderr/rc 都在同目录 `amd-build-v4.*`。
- 修订 socket guard v5 的实际测试 8 项全过：精确 IPv4 / 映射 IPv6 地址放行；其他 IP、端口、原生 IPv6、AF_UNIX、外部连接及普通 loopback 拒绝。stdout/rc：`amd/socket-guard-v5-test.stdout`、`amd/socket-guard-v5-test.rc`。v5 guard SHA-256 `4156d234c3e00330e9120a081b0dff6176ccaef1b99c3ce2df5d83ba68fc8a72`。
- Python 安全测试 9 项、Rust/Python 16 MiB 有界读取测试各 1 项均通过；合计 11 项 rc=0，实际输出 `logs/security-tests-v4.stdout`。另有 AMD import smoke rc=0、6 个受审脚本 AST/禁删 API 扫描通过，见 `amd/import-smoke-v4.*` 与 `logs/final-static-v5.*`。
- T511 原 bridge SHA `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9` 未改。重放只按冻结 quote 路径生成 calldata 并精确比对，不猜 minOut；cd0 只把 minProfit 改为 1，发送路径没有被调用。

## 文件与下一检查点

- 本次全部本地原件、脚本、测试及采样日志：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t526-20261016T161741Z`。本地报告：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t526-20261016T161741Z/reports/REPORT-T526.md`。
- AMD 只追加结果：`/data2/liq-t526-first-round-20261016T161741Z/`；重点查看 `logs/batch-v7.stdout`、`accounting.jsonl`、`raw/`、`out/replay_results.jsonl`、`out/cd0_results.jsonl`、`out/results.jsonl`、`out/checkpoint.jsonl`。
- 下一个可核检查点是 replay 按人口顺序继续追加；随后跑 exact BOUND 的 eth_call/eth_simulateV1，第一刻达到 14/20 时写 milestone，仍继续完成剩余行。未设置自动重启或 cron。
- 全程未派三级/子代理；未读真实 key、签名、发送、改生产服务、写生产账本、碰 `~/rh`。本线预期角色卡 `ops/t2/cliq/ROLE_CN.md` 在给定目录不存在；本轮按会话 AGENTS 与用户直接指令执行。

## 追加状态（2026-10-16T16:52:54+00:00）

UNIT MemoryCurrent=39219200 MemoryMax=4294967296 ActiveState=active
当前累计 logical=1340、raw seq=717、payload=786389 B（账本行 637）；replay exact BOUND=2/20，eth_call 仿真行=0。这是本次采样点；批次继续向 AMD `/data2/liq-t526-first-round-20261016T161741Z/` 追加。

## 最终采样（2026-10-16T16:53:27+00:00 UTC）

UNIT MemoryCurrent=39837696 MemoryMax=4294967296 ActiveState=active
累计 logical=1433、raw seq=810、payload=822845 B（账本 730 行）；replay exact BOUND=2/20，eth_call 仿真=0 行。当前日志尾部：`LOG_TAIL ["T526_RESULT {\"source_line\":131,\"identity\":\"0x94d143c9990b3c8412fec8582252c8881afc0c640fb5bcafddbaa592eb0d94e5|168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44|2026-10-16T15:53:11.879Z\",\"name\":\"90199860:2026-10-16T15:53:11.879Z\",\"result\":{\"target\":\"90199860:2026-10-16T15:53:11.879Z\",\"state_label\":\"N (head_state)\",\"block_hash\":\"0x94d143c9990b3c8412fec8582252c8881afc0c640fb5bcafddbaa592eb0d94e5\",\"quote_success\":true,\"final_out_wei\":\"8495055894020547\",\"gross_profit_wei\":\"87284441339437\",\"calldata_sha256\":\"168a9747c0f6863f66f3ba97576792bc14e344dd146b5edd6dae8a739fdc0b44\",\"calldata_bytes\":1252,\"calldata_hex\":\"0xac832dd5000000000`。批次仍活跃，详细增量以 AMD `/data2/liq-t526-first-round-20261016T161741Z/` 为准。
