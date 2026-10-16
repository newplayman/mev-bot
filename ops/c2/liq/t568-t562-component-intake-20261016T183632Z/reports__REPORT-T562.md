# T562 非作者独立代码审查与离线测试审计报告

- **审计任务**: T562 (T555 健康链路、Ohio 头参照桥接、Carry 记账与增量 Delta 独立审查)
- **审查角色**: 非作者独立审计员（原作者：luna，UUID `01a14558-1a8c-7b01-915f-d29dfd71a026`）
- **审查对象 ROOT**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t555-20261016T173851Z`
- **审计产物 ROOT**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t562-posthoc-health-audit-20261016T181538Z/evidence-t562-20261016T181538Z`
- **Controller 路径**: `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t562-t555-health-carry-independent-20261016T181538Z`
- **Spec 规范 SHA256**: `e461d64fb623f1a1bbf4283a2e4a288855387e519196bd07178d998af9ccff74`
- **受审 Manifest SHA256**: `28c6792e176f91d382c95ab3fce27d884952d3114c31ff1648e5bddcc5808670`
- **审计结论**: **组件 ACCEPT / 下游模拟阶段 DATA_PENDING (非 REJECT)**

---

## 一、核心审查结论摘要

| 审计维度 | 审查状态 | 判定说明 |
| :--- | :---: | :--- |
| **代码与架构安全** | **ACCEPT** | 38 个文件全面扫描，0 破坏性系统调用（无 `unlink`/`rmtree`/`os.remove`/`os.replace`/临时目录自动清理）；文件写入全为 `xb`（`O_EXCL`）独占创建或 `ab` 追加写入。凭据仅按路径引用，0 密钥内容读取。 |
| **人口与冻结源** | **ACCEPT** | 固定 20 人口（行号 130–149，SHA `709eb800...`）与 Targets（SHA `a0926021...`）完全冻结，未偷换“最新20”。T526 原账本 2841 行（SHA `bee042b4...`，logical 3544，rawseq 2921，累计 payload 1,695,425B）严格完整继承。旧 11 条 BOUND 结果逐条复用。 |
| **报价与搜索一致性**| **ACCEPT** | Rust 报价回放函数 `replay_target_state` 与 T526 原源逐字节完全一致（切片 SHA `7595f6ee...`）；10bps 滑点容忍（`LEG_MIN_OUT_HAIRCUT_BPS: u64 = 10`）与搜索参数未做任何篡改。 |
| **生产健康链** | **ACCEPT** | 家庭端点锁定 `192.168.3.111:8547`，仅开放 7 个安全读取 RPC 方法；支持 syncing 非 false 但校验 `currentBlock` 与 `highestBlock`；家庭 head 落后 Ohio <= 100 且请求目标深度 >= 10（历史块 <= head - 10）；异常暂停 60s，需连续 2 次正常恢复，15 分钟超时停机。 |
| **Ohio 参照与预算** | **ACCEPT** | Ohio 端点锁定 `172.31.20.134:8547`，仅限 `eth_blockNumber` 单一方法；经 Mac 既有 ControlPath 与 SSH 访问，0 其它 Ohio 历史，0 第三方 feed。预算控制锁定 25,000 logical / 10rps (350ms 间隔) / 总 256MiB / 单响应 16MiB。请求先占全局 logical 与 rawseq，失败亦完整入账 carry，无双写竞争。 |
| **测试与真实样本证明**| **ACCEPT** | 原作者 T549 9 项 + T555 11 项离线测试 100% 真实复现通过；新增 8 项 scope 反例测试全部通过。抽样 5 组真实 Ohio req/resp（seq 2926, 2931, 2936, 4080, 4085）与 controller 及 AMD 全局账本逐字段、逐 SHA、逐字节、逐时间与费用完全吻合。新增 source 141/142 exactBOUND 与原始 journal 逐字吻合。 |
| **下游模拟阶段** | **DATA_PENDING** | 当前 `cd0_results.jsonl` 未生成，`eth_call` 成功数为 0/20，未达成 14/20。此为下游数据待生产状态（DATA_PENDING），不作为前端安全与协议组件的 REJECT 理由，亦绝不虚报达到 14/20。 |

---

## 二、逐项审计取证与事实证明

### 1. 人口、源清单与报价参数（固定 20，10bps 冻结不变）

- **人口文件**: `official/POPULATION.jsonl`，字节数 35,651，SHA256: `709eb8005a51452dc3c9ec106481214355f287182bef6a6487628855a83ec561`，严格为 20 行（source_line 130–149），无样本挑选或篡改为新 20 条。
- **Targets 文件**: `official/TARGETS.jsonl`，字节数 32,392，SHA256: `a0926021b071af3f966e96a06f13e9b448bb835df81a419f6bc7748e6b593d33`，20 行。
- **SOURCE-MANIFEST**: `official/SOURCE-MANIFEST.json`，字节数 9,109，SHA256: `d42b134d5ac6db5aefd3b5ef9a7092e9021b6d53f9ef20e61b52f7d305d5de57`。
- **T526 原账 Carry**: `carry/t526-accounting-readonly-copy.jsonl`，字节数 1,816,146，SHA256: `bee042b44d4db7c1a539fe5404ee3190dea135e7d698885511032f9bc0a9c55c`。末行指标：
  - `cumulative_rpc`: 3544 (logical carry)
  - `seq`: 2921 (rawseq carry)
  - `cumulative_bytes`: 1695425 (1,695,425 B)
  - 总行数: 2841 行。
- **旧 11 条 BOUND 复用**: `carry/t526-replay-results.jsonl`，SHA256: `8cb0cf8c172576fccabdbb1a5a23d991a01c47d45f64f594b4ddb8709af63a5c`，共 11 行（对应 source_line 130–140），各字段完全保留原样复用。
- **Rust 报价函数比较**:
  - T526 原源 `scripts/t526_original_main.rs` (SHA `1d8da10f1689f07a68a17e290d5abfb33c30476ab8089aeab3ed02b40ed0af81`) 与 T555 源 `scripts/main_t555_v4.rs` (SHA `1845584cae4487346ce747c675b3cbf307561af7393a1cc1c3e7a322e0d8bf1f`) 中的 `fn replay_target_state` 逐字节比对完全相同。
  - 函数切片 SHA256: `7595f6ee2698d4ab9c38c3cf28c4ee79e296d214d84717d69e292482e4abe3aa`。
  - 参数冻结：`const LEG_MIN_OUT_HAIRCUT_BPS: u64 = 10;`，10bps 报价剪裁不变。

### 2. 生产健康链路与只读 Ohio 参照

- **家庭归档节点约束**:
  - 端点硬编码且锁定: `HOST = "192.168.3.111"`, `PORT = 8547`，`FAMILY_CHAIN_ID = 4663`。
  - 方法白名单严格限定为只读方法（`eth_chainId`, `eth_syncing`, `eth_getBlockByNumber`, `eth_blockNumber`, `eth_getCode`, `eth_call`, `eth_simulateV1`），严禁任何 `eth_send*`、`personal_*`、`wallet_*`。
  - Syncing 状态允许 `False`，若为同步对象则严格要求必须包含 `currentBlock` 与 `highestBlock` 字符串字段。
  - 家庭 Head 滞后 Ohio 上限 <= 100 块（`MAX_FAMILY_LAG_BLOCKS = 100`）。
  - 目标块深度至少 >= 10 块（`MIN_TARGET_DEPTH_BLOCKS = 10`，即请求历史块 <= family_head - 10）。
  - 时钟新鲜度要求：家庭与 Ohio 参照在当前时间的 [-10s, +30s] 窗口内，超出则判定为 STALE。
  - 异常暂停 60s（`PAUSE_SECONDS = 60`），必须连续 2 次采样正常方可恢复（`consecutive_good >= 2`），异常累计超过 15 分钟（`HEALTH_TIMEOUT_SECONDS = 900`）立即抛出 `HealthTimeout` 停机。
- **Ohio 参照通道约束**:
  - 仅请求单一方法 `eth_blockNumber`，参数必须为空列表 `[]`，方法扩展（如 `eth_getBlockByNumber`）直接抛 `ProtocolError`。
  - 仅通过 Mac 端本地已有的 SSH ControlPath `/Volumes/My Passport/Local-Migrations/codex-t2/cm-cliq-rh2-20261016.sock`，经证书 `~/.ssh/aws-rh.pem` 路径引用，连接 `ubuntu@18.188.1.151`，执行固定的 curl 命令请求 `http://172.31.20.134:8547` 的 `eth_blockNumber`。
  - 绝对 0 密钥读取行为（代码中仅传递证书文件路径作为 ssh 参数，未以任何 open/read 方式读取密钥字节）。
  - 0 其它 Ohio 历史请求，0 第三方 feed/public RPC。
  - 审计员全程未向外部真实节点发出任何额外 RPC，仅使用既有落盘 raw 和 127.0.0.1 假服务。

### 3. 唯一记账者与预算约束（先占预分配与 Fail-Closed）

- **预算物理硬上限**:
  - 全局逻辑调用上限: <= 25,000（`RPC_CAP = 25_000`）
  - 速率上限: <= 10 rps（每次调用强制间隔 >= 350ms）
  - 总载荷上限: <= 256 MiB（`TOTAL_BYTES_CAP = 268,435,456 B`）
  - 单响应上限: <= 16 MiB（`RESPONSE_CAP = 16,777,216 B`）
  - 运行资源限定: nice 10，内存上限 4GiB (`MemoryMax=4294967296`)，禁止 Swap (`MemorySwapMax=0`)。
- **预占式记账与失败 Carry**:
  - 发送请求前，调用端先执行 `logical_id = self.logical + 1, seq = self.seq + 1`，将请求报文使用 `xb`（`O_EXCL`）写入本地 `raw/req_...` 文件。
  - 任何网络超时、HTTP 状态码异常、JSON 解析错误或协议不匹配，均立即将请求大小（及可能收到的响应大小）累加至 `cumulative_bytes`，并在 `accounting.jsonl` 中写入带有错误状态的记录，严格保证逻辑编号与序号全局递增，绝无空洞、绝不回滚、失败亦 carry！
  - 记账字段严格闭环绑定：`seq`、`id`、`method`、`req_sha256`、`resp_sha256`、`req_bytes`、`resp_bytes`、`requested_at_utc`、`received_at_utc` 彼此锁死，单端点唯一记账，绝无双写竞争。
- **Fail-Closed 保护机制**:
  - 响应缺少 `0x` 前缀、非合法十六进制字符、包含 JSON-RPC error 对象、ID 不匹配、HTTP != 200、超出单响应 16MiB 限制、超出全局 25,000 次或 256MiB 预算，均无条件 fail-closed 抛出异常中断执行。
- **破坏性调用扫描结果**:
  - 全库 38 个源码与脚本文件静态扫描完成，报告存盘于 `scans/forbidden_calls_scan.json`。
  - 受审的新增/修改文件（`main_t555_v4.rs`、`posthoc_batch_t555_v2.py`、`controller_t555_v7.py`、`t555_ohio_protocol.py`、`t549_head_guard.py` 等）中**活动违规项为 0**（无任何 `unlink`/`rmtree`/`os.remove`/`os.replace`/临时目录自动清理）。写入全部使用独占创建 `xb` 或追加写入 `ab`。

### 4. 离线测试复现、Ohio 样本对账与已知 PID 运行状态

#### (1) 模块离线测试重跑（全部 100% 通过）
在启用 Auditor Egress Guard（强行拦截非 127 外部网络连接，阻断真实 RPC）的条件下，执行全套离线测试：
- **T549 9 项离线测试**: 全部通过 (9/9, rc=0, 耗时 0.013s)，真实日志存于 `logs/t549_rerun.stdout`, `.stderr`, `.rc`。
- **T555 11 项离线测试**: 全部通过 (11/11, rc=0, 耗时 0.013s)，真实日志存于 `logs/t555_rerun.stdout`, `.stderr`, `.rc`。
- **Scope 反例测试 (8 项新增边界测试)**: 全部通过 (8/8, rc=0, 耗时 0.013s)，真实日志存于 `logs/scope_counterexamples_run.stdout`, `.stderr`, `.rc`。

#### (2) Ohio 原始请求/响应抽样（5 组真实样本逐项核对）
抽取受审 ROOT 下 5 组真实 Ohio req/resp（seq 2926, 2931, 2936, 4080, 4085），与 Mac 端 controller `ohio_bridge.jsonl` 及 AMD 全局 `accounting.jsonl` 进行了逐 SHA、逐 ID、逐时间戳、逐字节与费用预算累计的严格对账（详见 `reports/ohio_accounting_proof.json`）：
- **Seq 2926 (ID 3549)**: raw req/resp SHA 与 bridge 及 AMD 完全一致，`cumulative_rpc=3549`, `cumulative_bytes=1700534`，匹配通过。
- **Seq 2931 (ID 3554)**: raw req/resp SHA 与 bridge 及 AMD 完全一致，`cumulative_rpc=3554`, `cumulative_bytes=1704401`，匹配通过。
- **Seq 2936 (ID 3559)**: raw req/resp SHA 与 bridge 及 AMD 完全一致，`cumulative_rpc=3559`, `cumulative_bytes=1710062`，匹配通过。
- **Seq 4080 (ID 4703)**: raw req/resp SHA 与 bridge 及 AMD 完全一致，`cumulative_rpc=4703`, `cumulative_bytes=2162906`，匹配通过。
- **Seq 4085 (ID 4708)**: raw req/resp SHA 与 bridge 及 AMD 完全一致，`cumulative_rpc=4708`, `cumulative_bytes=2165183`，匹配通过。

#### (3) 新增 Source 141 & 142 exactBOUND 与原始 Journal 比对
比对原始日志 `WOULD-SEND-RESEARCH-ONLY.jsonl`、`TARGETS.jsonl` 与 AMD 实际产出的 `replay_results.jsonl`（详见 `reports/source141_142_bound_verified_proof.json`）：
- **Source Line 141**:
  - 原始 Journal sequence 141 (nonce 140) calldata SHA: `77160a4eba2806b4929cf2bfdee990f78190fea46097c5cf73eac65ec7c658fd`，字节数: 1220。
  - Targets 预期 calldata SHA: `77160a4eba...`，字节数: 1220。
  - Replay 产出 calldata SHA: `77160a4eba...`，字节数: 1220，`bound_status="BOUND"`，`sha_exact_match=True`。
  - 严格保持 BOUND 状态，未虚假标注 eth_call 成功。
- **Source Line 142**:
  - 原始 Journal sequence 142 (nonce 141) calldata SHA: `15072169c959fe2b688514e57ceb2acdd448f832618a2dcd131ccfaa27374a29`，字节数: 1572。
  - Targets 预期 calldata SHA: `15072169c9...`，字节数: 1572。
  - Replay 产出 calldata SHA: `15072169c9...`，字节数: 1572，`bound_status="BOUND"`，`sha_exact_match=True`。
  - 严格保持 BOUND 状态，未虚假标注 eth_call 成功。

#### (4) 运行中 PID 安全字段查询与动态 Accounting 只读快照
- **Mac Controller**: 仅按已知 PID `97870` 查询安全字段，状态 `Ss`，持续只读监听，未进行 kill/restart。
- **AMD Runner**: 仅按已知 PID `1628681` 及精确 scope `t555-posthoc-ohio-head-20261016T173851Z.scope` 查询安全字段，状态 `SNs`，`nice=10`，内存 `70.0M`（上限 4.0G，Swap=0），持续正常运行中。
- **动态 Accounting 与 Replay 冻结快照**:
  - 采用独占模式（`xb`）在新路径保全只读快照，绝未修改生产或原 copy：
    - `snapshots/amd_accounting_frozen_20261016T1820Z.jsonl` (3,178,623 B, SHA256: `01ad7852c154cb5e6e03d462c6c2013b8242115dd986ecee639439d31fad47c3`)
    - `snapshots/amd_replay_results_frozen_20261016T1820Z.jsonl` (68,037 B, SHA256: `8fbbf8afdddeadd8efc8656d8f21cdad0aaa95ae39da6a5face2253e5404143b`)
    - `snapshots/mac_ohio_bridge_frozen_20261016T1820Z.jsonl` (24,400 B, SHA256: `7cdc677f563b99062a1050844c7e376197a423fdc0dbda34ea346637c2b01007`)

---

## 三、最终评审决策

基于对代码安全性、预算管理完整性、数据一致性以及测试结果的独立审查：
1. **代码与协议组件**: **ACCEPT**。所有健康监控、Ohio 头参照桥接、预占记账和防破坏设计均符合技术规范与安全边界。
2. **下游模拟状态**: **DATA_PENDING**。下游 eth_call / cd0 阶段仍在等待批次产出（当前 0/20，未达成 14/20），此为正常依赖阶段，非组件代码缺陷，不以此伪造 REJECT，亦不谎报达成。
3. **交付状态**: 审查完成，提交 C2，0 资金调用，0 外部影响。
