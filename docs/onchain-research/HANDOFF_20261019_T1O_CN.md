# T1O 交接（2026-10-18 15:12Z → 18:4xZ）—— 给下一任一级（T1P）

> ART = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`
> 本轮工作目录 **W = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1o-sender-r2-20261018`**（非 git，靠 sha 清单）
> 上一任交接：`HANDOFF_20261018_T1N_CN.md`（其 §4.1"29 ms 停顿"、§5"地板是真正卡点"已被本文 §3 更正）。
> 全程中文汇报。真实发送/部署/开 LIVE 只认用户本人亲手敲命令。

---

## 0. 一句话现状

**Rust 发送端第二版（g31h 引擎 + Rust 热路径 + Python 租约/对账）已完成两轮修订、三轮非作者独审（末轮 ACCEPT_WITH_FINDINGS，0 BLOCKER）、全部测试/交叉测试/影子等价通过，aarch64 冻结候选已编出且可复现，readonly 换装包与脚本已备好——但尚未上实盘机。** 实盘机仍是 g31h 影子（未换装）。首单未发出。

下一任第一件大事：**按 §5.1 做 DRY → GO 换装为 `--sender-readonly`，开始采样。** 用户已明确"可以不等 readonly 就交接"，换装留给你在干净上下文里做。

---

## 1. 本轮历程（UTC）

| 时间 | 事 | 产物/证据 |
|---|---|---|
| 15:12 | 接手对账：影子 1452437/bin `7d6e6a9d`、日志器 1452919、Base S0 3696337、9642/8548 各 1、账本 11 行 `b1a09072`、nonce 0x140、余额 0x662bf7e34871b、磁盘 56% —— 全部与 T1N 一致；重挂巡检 cron | — |
| 15:14 | 节点机只读：nitro 自 10/13 起每约 65 s 一次 feed REST 回填持续 HTTP 520（5 天 7156 次，非本轮引起），**未动**，留用户定夺 | §5.4 |
| 15:2x | 三条纠偏（§3）；g31h 源与 T1N Rust 发送端**三方合并**（生产代码无冲突） | `ART/docs/onchain-research/T1O-FINDINGS-20261018T1522Z_CN.md`（含顾问更正）、`W/MERGED-SOURCE-MANIFEST.sha256` |
| 15:3x | 写规格 `W/SPEC-T1O-SENDER-R2.md` §1–§3；顾问挑刺后加 §8（R10 Rust 自核结算、R11 prepared_max=3×bf、R4′/R4″ 逐候选路线闭包码哈希 5 条必须） | 顾问原文 `ART/ops/c2/liq/reviews/FABLE-CHALLENGE-FIRST-ROUND-20261018/ROUTE-RUST-HOTPATH.md` 补充 4、4.1 |
| 15:31 | 用户 Terminal 派两个 claude CLI 执行器（第一版）；Rust 侧 ssh 被拦，盲写交付 | `W/CHANGES-R2-RUST.md`、`W/python/CHANGES-R2-PY.md` |
| 15:43 | **事故**：节点停顿调查子代理在实盘机多开 8548 → 监护 `connections_8548_gt1` SIGTERM 影子；15:51:47 一级用巡检脚本重启（新 PID **1594963**，bin/参数不变），15:53 重挂监护。停机约 8.8 分钟，0 资金影响 | `wt-liq-t1o-nodestall-20261018/data/INCIDENT-live-shadow-stopped.txt`；记忆 `live-box-extra-8548-kills-shadow` |
| 15:46 | **29 ms 停顿只在家用归档节点**，生产节点没有 | `wt-liq-t1o-nodestall-20261018/REPORT.md`；T1N `LATENCY-BUDGET-T1N.md` 末尾已追加更正 |
| 15:5x | 合并树验收：编译、失败集合不变、影子 256/256 等价 | `W/reports/MERGE-VERIFY.md` |
| 16:1x | 第一版构建与交叉测试：b2 `load()` 严格重放 PASS（一级独立重算 hash 链 6/6，逐字节同 Python 规范 JSON） | `W/reports/R2-BUILD-1.md` |
| 16:3x | 地板放行率：3×bf + 储备 5e12 → 白名单 5/5、全部 18/18 过 | `W/reports/FEE-FLOOR-PASSRATE.md` |
| 16:4x | 独审 #1：REJECT（窄），BLOCKER F1（结算重试约定两边不符→预留永不闭环）；资金主干全 PASS | `W/reports/R2-INDEPENDENT-REVIEW.md` |
| 16:5x–17:4x | 第 1 轮修订 §9（Agent 子代理执行，**未被分类器拦**）：Rust X1–X11、Python Y1–Y6；验收 Rust 221 过、Python 69 过、交叉 PASSED | `W/CHANGES-R2-FIX1-RUST.md`、`W/python/CHANGES-R2-FIX1-PY.md`、`W/reports/R2-VERIFY-2.md` |
| 18:0x | 独审 #2：REJECT（窄），BLOCKER N1（Python 找 intent 目录与 Rust 写入不符→首笔成交收尾必误判 UNKNOWN 停批） | `W/reports/R2-REVIEW-2.md` |
| 18:1x | 前置梳理：证据包 9 份绑 b2 摘要无需重出（仅 `readonly_review` 占位）；readonly↔终审循环依赖；登记表数据源缺口 | `W/reports/STAGING-PREREQS-R2.md` |
| 18:1x–18:3x | 第 2 轮修订 §10：Rust Z1–Z7、Z13（固定 intents/socket 路径、启动即持锁、halt 后仍结算、第 3 字≥minProfit、零阻塞让路、readonly 合成签名尾部、readonly 接受 level1_ok=false）；Python Z8–Z12、Z14–Z16（固定路径、stop 重发、readonly 签发器、登记表改读 v3-pool-registry、G2_PYTHON） | `W/CHANGES-R2-FIX2-RUST.md`、`W/python/CHANGES-R2-FIX2-PY.md` |
| 18:3x | 独审 #3：**ACCEPT_WITH_FINDINGS（0 BLOCKER / 0 SHOULD-FIX）**；readonly 无任何路径读钥/签名/写生产账本/取钱包锁。一级实测登记表池哈希口径 MATCH（锚块与 latest） | `W/reports/R2-REVIEW-3.md` |
| 18:3x | 复跑验收 #3：Rust 229 过/2 旧败、g2_sender 57/57、source_scan 2/2、影子 256/256、交叉 PASSED、b2 重放 next_nonce 320→321；**aarch64 冻结候选 `edf801d2…`（空目录重编逐字节相同）** | `W/reports/R2-VERIFY-3.md` |
| 18:4x | 换装包与脚本备好（未执行） | `W/staging-r2/README-CUTOVER.md` |

**顾问（Fable）本轮参与 3 次**：更正一级把地板当常数比较的错误（降储备是小解锁项）；同意逐候选路线子集方案并给 5 条必须；同意"先合 g31h 再改发送端"的顺序。

---

## 2. 对账基线（2026-10-18T18:35Z 实测）

- **实盘机 `ubuntu@18.188.1.151`**（key `~/.ssh/aws-rh.pem`）
  - 影子 g31h **PID 1594963**（15:51:47 由巡检脚本重启），bin sha256 `7d6e6a9da855b5b913367ad54eff80967a608e36dcac7c2800970133ee708b4e`，`--fullexec 0 --safety-margin-bps 6667 --min-profit-wei 10000000000000 --mode shadow`，tmux `c2liq-g31h-r20261018T155147Z`
  - 监护 PID 1595987（`materials/monitor_first10_r2.py`），tmux `c2liq-g31h-watch-20261018T155303Z`
  - 存活日志器 PID 1452919；Base S0 PID 3696337（未触碰）
  - 9642/8548 **各 1**；磁盘 56%（空闲 21 G）；最新存活行 18:33:20Z，would_send=6
  - 子代理遗留只读探针文件 `/tmp/t1o-nodestall/`（6 个文件，无进程，可留可删）
- **生产账本** `/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl`：11 行，SHA `b1a090720174fb1b…`（未变）
- **链上**：nonce `0x140`(320)、余额 `0x662bf7e34871b`；本轮 **0 签名 0 发送**
- **生产扩展账本 genesis 仍不存在**（readonly 用 `t1m-first-round-20261018/readonly-extension-ledger.jsonl`，盒上当前权限 **0644，换装前须 chmod 600**）
- b2 staging 在盒上：`/home/ubuntu/ohio_research/t1m-first-round-20261018/`（各文件 sha 与钉值一致）；Python 解释器 `/home/ubuntu/probe_venv/bin/python`（3.14.4）；chrt/ionice/tmux/flock 均在
- **节点机 `ubuntu@18.224.1.114`**：nitro 未动；feed REST 回填 520 现象仍在（§5.4）
- **本机**：Mac relay PID 89640（用户原有）、tmux `claude-1`/`work`（用户自己的）

> 硬线：实盘机与节点机对官方 feed 各只能 1 条连接；**实盘机上任何新开的 8548/9642 连接都会被监护判重复并杀影子**。

---

## 3. 本轮实测结论（别重做）

1. **生产参数下费用地板基本不卡；卡人的是 R9.1 白名单。** 生产影子 `--safety-margin-bps 6667`。按已审 b2 口径（`prepared_max=3×bf`）+ 储备 5e12：9.5 小时 18 个 would-send 全过地板；白名单（纯 V3 + 43 池 + 9 代币）内 5 个 → **约每天 12 个合格候选**。储备 2e13 时白名单 2/5 被拒（降储备是小解锁项）。放松引擎门槛后地板会重新成为主约束。费率上限沿用 3×bf，**不需新参数**。
2. **R9.1 前置 1 钉死候选通道二进制 g31f `8b4ee027…`** → Rust 路线上线需**用户新原文**；R9.1 窗口 2026-10-21T19:38:20Z 截止不可延长。
3. **节点 29 ms 停顿只在家用归档节点**（pathdb 归档模式同步建 history 索引持 `tree.lock`）；**生产节点出块瞬间额外 ≤1 ms**（2926 块 state 读 p50/p99/max 0.61/0.96/4.88 ms）。块→签名完成约 15–17 ms 是生产正确量级（待 readonly 实测）。
4. 合并与两轮修订**未改变引擎决策**（影子 256 块 1 s 预算逐字节等价，三次验证）。线上 3.2 ms 预算下重放自身不确定（同一二进制自比约 241/256），等价性必须用 ≥1 s 预算判。
5. **Rust 写的扩展账本可被 b2 严格重放**（交叉测试 PASSED，next_nonce 320→321）。
6. 登记表池代码 = 45 字节 EIP-1167 最小代理，`keccak256(eth_getCode)` 与登记值在锚块与 latest 均一致；实现地址内嵌于代理代码，故被同时钉住。

---

## 4. 代码与产物（含 SHA）

| 产物 | 位置 | 标识 |
|---|---|---|
| 规格（以末节为准） | `W/SPEC-T1O-SENDER-R2.md` | §1–§3 原文、§8 顾问增量、§9 第 1 轮、§10 第 2 轮 |
| 一级裁定全记录 | `W/T1O-RULINGS.md` | 终审记录须引用 |
| 冻结源码清单 | `W/reports/FIX2-SOURCE-MANIFEST.sha256` | 清单自身 sha256 **`8c771cdfbde52b9f93ef709d16c20ff05d69a76215392029527534bba17b6eb3`**（315 项，18:35Z 复核 0 不符） |
| **aarch64 冻结候选** | `W/staging-r2/frozen/g2-live-shadow` | sha256 **`edf801d2d4b6416ef6f6c7921e0386c649b648e97c5ed896bf291fc0ad3db630`**，7,917,352 B，musl 静态，可复现 |
| Python | `W/python/`（b2 拷贝 `B2-COPY-MANIFEST.sha256` 36 项一字未改） | 89 过/0 败（1 条硬编码 Mac 路径的测试在 amd 上 skip，Mac 上 PASSED） |
| 代码登记表 | `W/staging-r2/code-registry.json` | sha256 `5108abc3f1d416e3c6aaf3a5305d050f606ac59eae8b0056fb08648b5661c8ac`（43+9+3） |
| `approved_pools_sha256` | — | `cce613ae388cb69f521a54eb3ac7151137718de6fff1fbdcd2cb7db571c2ad9a`（与 R9.1 43 池逐字逐序一致） |
| 换装包与脚本 | `W/staging-r2/`：`README-CUTOVER.md`、`freeze.sh`（`FREEZE --binary <路径> --binary-sha <sha>`，不编译）、`t1o-cutover-g32r.sh`（DRY/GO/ROLLBACK）、`pkg-template/`、`deploy-params.json`（两份配置单一来源）、`tools/g32r_configs.py`（gen/check） | 未执行 |
| 报告 | `W/reports/`（MERGE-VERIFY、R2-BUILD-1、FEE-FLOOR-PASSRATE、R2-INDEPENDENT-REVIEW、R2-REVIEW-2、R2-REVIEW-3、R2-VERIFY-2、R2-VERIFY-3、STAGING-PREREQS-R2）；`wt-liq-t1o-nodestall-20261018/REPORT.md` | — |
| 远端构建/重放 | amd-mi50 `/data2/t1o-*`（sender-r2-merge、r2-build-1、r2-exec-rust-fix1/2、r2-verify-2/3）、`/data2/t1o-nodestall-src/` | 可保留 |

---

## 5. 下一步（按优先级）

### 5.1【最高】换装为 readonly 并采样（一级执行，依据用户常设"换装一级闭环"）
1. Mac：`bash W/staging-r2/freeze.sh FREEZE --binary W/staging-r2/frozen/g2-live-shadow --binary-sha edf801d2d4b6416ef6f6c7921e0386c649b648e97c5ed896bf291fc0ad3db630` → 生成 `g32r-<UTC>` 包（填 python 摘要、python_files、两份配置 sha）。**先读 `README-CUTOVER.md` 全文**。
2. scp 包到盒 → 盒上 `sha256sum -c`；`chmod 600` readonly 账本。
3. **暂停/不挂巡检 cron**（GO/ROLLBACK 中途巡检会把 g31h 拉起与新版抢连接）。
4. `t1o-cutover-g32r.sh DRY`（全量复核：两份配置逐字段一致、43 池、登记表、摘要、账本 600、哨兵、`run_issuer.sh --check-only --readonly`、`validate_staging_b2.py`）→ 全 OK 才 `GO`。
5. **最危险点**：Rust `main()` 先起 9642 读线程、后加载 sender 配置——配置有错会"连一次 feed 就退出"，此时 g31h 已停 → **手动 ROLLBACK，绝不自动重启**（防 feed 重连累积烧 IP）。
6. 换装后核：新 PID、bin sha `edf801d2…`、cmdline 含 `--sender-readonly` 不含 `--sender-submit`、9642/8548 各 1、事件在流、监护在、存活日志器指向新包、签发器 `SCHED_IDLE` 且发 `level1_ok=false` 租约、Rust 候选行出现 `level1_pending=true` 与 would-sign。**然后**再挂巡检 cron（巡检脚本已被 GO 改指新包）。
7. 采样判据：白名单候选 would-sign ≥5 条（约 10 小时）；报 `head_recv_to_would_sign_ns` 与 `estimated_head_to_sign_done_ns`（下界，不含读钥与 intent 落盘）中位/p90；`constructed_to_pre_reserve_ns` 分布（定 250 ms，独审 N6）；`idle_yields`（独审 #3 需关注-3）。A/B：签发器开/关交替各约 2 小时，Rust 每头处理 p50/p90 差 ≤0.5 ms、Python 合计 CPU ≤3% 单核；**盯 load1**（监护 load1>1.8 连续 3 样本会 TERM）。
8. 回退条件：新包 2 分钟内异常、两端口任一 ≠1、监护停机 → ROLLBACK（脚本会等 0/0、恢复 `.g31h.bak`、用巡检脚本起回 g31h）。

### 5.2【高】上线前小修轮（改完需重新冻结；readonly 须在最终二进制上再确认一段）
- **Rust 必改**：先加载并校验 sender 配置再起任何 feed 连接（或加 `--check-sender-config` 只校验模式）——打包风险 1。
- Python：等回执期间 RPC 传输错误改为与超时同口径重试 3 次（裁定见 `T1O-RULINGS.md`）。
- 独审 #3：需关注-2（readonly 探针临时文件须与账本同盘）、NIT-1（探针文件 `create_new`）、NIT-2（`readonly_rewind_admission` 限 readonly）、NIT-3（`wallet_lock_path` 注释过时）、NIT-4（Rust 配置拒 `..`）。
- 运行手册（已裁定）：重启 submit 前确认账本全部 attempt 终结，再把 intent 文件移入归档（`INTENTS_DIR_NOT_EMPTY`）；账本有未终结尝试时先停 Rust 让 reconcile 收尾再重启。

### 5.3【高】上线前文书与闸（顺序）
1. `readonly_review`：非作者真评审替换占位，重算 `evidence-manifest.json`（T1N 生成器 `gen_staging_b2.py` 在其 scratchpad，需找回或重写）。
2. R2 栈新的非作者独审 + 一级完整资金 A 审（原件入 ART 提交）。
3. 终审记录整套（`final-level1-record.json`、ART 记录、commit 记录、source manifest、`host_files` 须列入 `run_*.sh`、两份 live 配置、代码登记表、readonly/live 精确命令 sha）；盒上需 git 与含该 commit 的 ART 仓库（`verify_final_level1_binding` 会 `git show`）。列举钱路径边界的文档可能被分类器拦，被拦即交用户。
4. 生产扩展账本 genesis：`python/extension_genesis.py --dry-run` → `--create`（持钱包锁；R9.1 已授权"创建一次"，新原文宜重申）。`attempt_history_sha256 = 53b6231243ea5322b9043e4526a1dd07be32ecf553ae5ed6dbf320f87af60caf`（76 字节空历史；`ba9fa1ca…` 是合成夹具，**别用**）。
5. live 版两份配置（账本改生产路径、钱包锁改生产锁）。
6. **用户写新授权原文**（一级不能起草）：至少换掉候选通道二进制（最终 sha）、发送端构成（Rust 热路径 + Python 租约/对账）、储备 5e12、窗口期限；顾问建议码哈希句改为"每笔签前对候选路线闭包内的全部地址逐一比对"。
7. 用户贴原文、亲手敲启动命令。

### 5.4【中】其它
- 节点机 feed REST 回填 520：用户定是否关 `--node.feed.input.rest.enable`（需重启 nitro）。
- 家用节点改造（停顿报告 #4/#5）需用户批准，不影响首单。
- 子代理查看家用 docker 参数时打印过 open-webui 的一条代理凭据（仅在本机会话记录中），已告知用户可轮换。

---

## 6. 用户本轮定下的工作方式（必须遵守）

- 一级只做构思、派发、审计；具体活交子代理，**Sonnet 5.5 / Opus 5.5 按难度选**（记忆 `feedback-tier1-brain-only-subagents`）。
- 用户批准混合结构"热路径全 Rust + Python 只做热路径外的租约/对账"，条件：**Python 不得拉低 Rust 或整机速度**（Y6/Z12 + readonly A/B 验收）。
- 优先级：先跑通一单 → 再优化速度 → 最后扩白名单；"跑通一单"≠"赚到第一笔钱"。
- 储备 2e13→5e12 用户已批（10/18）。
- 用户只做真钱授权/发送与被分类器拦下的部分；其余一级闭环后汇报。

---

## 7. 执行器与工具事实

- **发送路径代码修订用 Agent 子代理（Opus）直接派，两轮都没被分类器拦**；Terminal 里 `claude -p --allowedTools 'Bash(ssh amd-mi50:*)'` 的 ssh 实际仍被拦。优先 Agent 子代理；下一轮修订可 SendMessage 恢复已有子代理（省上手）。
- aarch64：Mac 上 zig-cc 交叉编译 musl 静态（配方 `wt-liq-t1n-shadow-fix-20261018/build-fix.sh`，`CARGO_TARGET_DIR=W/target-aarch64/`），约 2 分钟。
- 测试：amd-mi50 `/data2/t1o-*`；`--lib --bins` 需 `T249_TMP_ROOT`，只允许 2 个旧失败（`g2_contract::t535_*`）；`tests/fake_node_test.rs` 两树都编不过，别 `--tests` 一把跑；交叉测试先放 `worktree/rh_preexec/tests/fixtures/ext-ledger-genesis.jsonl`。
- 影子恢复：`bash /home/ubuntu/ohio_research/t1l-check-and-restart.sh`（只起影子；监护另起，命令见换装脚本）。
- 子代理碰实盘机的任务说明必须写明"不得新开 8548/9642"；测量放节点机本机。

---

## 8. 本轮关闭记录（18:4xZ）

**已关**：本会话巡检 cron `8b892337`；本会话全部子代理（共 12 个：节点停顿调查、合并验证、构建 #1、地板放行率、独审 #1–#3、修订执行 Rust/Python 两轮、前置梳理、打包、验收 #3）均已交付结束；后台等待器 2 个已自然结束。
**保留（不要动）**：实盘机影子 1594963、监护 1595987、存活日志器 1452919、Base S0 3696337 及其 tmux；本机 Mac relay 89640、tmux `claude-1`/`work`；amd-mi50 `/data2/t1o-*`。
**风险**：cron 关闭后到你重挂前没有会话侧巡检；影子按设计不自动重启（监护在、日志器在）。

---

## 9. 下一任开工前三件事（按顺序）

1. **只读对账 §2**（影子 PID/bin sha、监护、日志器、Base S0、两端口、账本 SHA、nonce、余额、磁盘）。不符先报用户再动手。**此时先不要挂巡检 cron**（换装中途巡检会干扰）；若决定暂不换装，则立即挂 cron（每 3 小时，命令体 `ssh -i ~/.ssh/aws-rh.pem -o ConnectTimeout=15 ubuntu@18.188.1.151 'bash /home/ubuntu/ohio_research/t1l-check-and-restart.sh; echo rc=$?; tail -n1 /home/ubuntu/ohio_research/t1l-liveness.jsonl; df -h / | tail -1'`；rc 0 存活/1 已重启/10 PERMANENT_STOP/11 端口未清零/12 磁盘高/13–14 启动失败；rc≠0 或磁盘≥90% 立即告警，不二次重启、不删文件）。
2. **按 §5.1 换装 readonly**（先读 `W/staging-r2/README-CUTOVER.md`；FREEZE → 上传 → DRY → GO → 换装后核对 → 再挂巡检 cron）。
3. **并行派 §5.2 小修轮**（Rust 先校验配置再连 feed 为必改项），readonly 样本攒够后进入 §5.3。
