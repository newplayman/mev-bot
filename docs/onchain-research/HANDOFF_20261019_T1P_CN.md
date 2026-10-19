# T1P 交接（2026-10-18T18:41Z → 2026-10-19T06:1xZ）—— 给下一任一级（T1Q）

> ART = 本仓库（分支 `claude/onchain-arbitrage-research-b5afe3`）
> **W3 = `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t1p-sender-r3-20261019`**（非 git；FIX3/R3-8/R3-9 源码、staging-r3 工具、全部报告、`STATUS-T1P_CN.md` 逐条流水）
> W = `wt-liq-t1o-sender-r2-20261018`（T1O 的 FIX2 冻结版，只读）
> agy 工作树 = `wt-t1p-agy-docs-20261019`（ART 的 git worktree，分支 `claude/t1p-agy-docs-20261019`）
> 上一任：`HANDOFF_20261019_T1O_CN.md`。本轮报告原件拷贝在 `ops/c2/liq/reviews/T1P-20261019/`。全程中文汇报。

---

## 0. 一句话现状

**实盘机在跑 g32s readonly（Rust 发送端最终二进制 `d63597ec…` + Python 签发器 --readonly），全部上实盘的文书与工具已备齐、用户新授权原文已到位；唯一在等的是第一个白名单候选在 readonly 里走到 would-sign。** 出现后按 §5 走完 S2（用户已原话批准全部上传与 DRY），最后把 GO 一行命令交用户本人敲。首单未发，0 签名 0 发送。

---

## 1. 本轮历程（UTC）

| 时间 | 事 | 证据 |
|---|---|---|
| 10/18 18:41 | §2 对账全吻合（g31h 1594963 / `7d6e6a9d`、账本 `b1a09072`、nonce 0x140、余额 0x662bf7e34871b） | W3 `STATUS-T1P_CN.md` §1 |
| 18:48 | FREEZE g32r → DRY 0 FAIL → **GO（用户明确同意，首次 GO 被分类器拦）**：g31h → g32r readonly（`edf801d2`） | 同上 |
| 18:5x–20:3x | 派 §5.2 小修轮 FIX3：Rust（R3-1 先校验配置再连 feed + `--check-sender-config`、NIT-1–4、同盘观测、idle-yield 计数与保底、R3-7 头变子因诊断）、Python（等回执/回执后读传输错误重试 1+3）；打包工具 staging-r3（readonly→readonly、readonly→live、live-r3 监护、目录规则 R1–R5） | `CHANGES-R3-FIX3-RUST.md`、`python/CHANGES-R3-FIX3-PY.md`、`reports/R3-PACKAGING-SANDBOX.md` |
| 20:5x | 独审 #4 ACCEPT_WITH_FINDINGS（SF-1 源码清单漏兄弟 crate、SF-2 live GO 不等监护）→ 修 | `reports/R3-REVIEW-4.md` |
| 21:1x | **首单真卡点定位**：nodestate 路径 base fee 取 health_main 500 ms 轮询值，sender 预检要求 == 头 N → 白名单候选 3/3 被 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` 拒（实盘 2260 行 exec_sim 中 2246 行 engine_bf≠head_bf）。**不修则实盘永远签不出** | STATUS §5 |
| 22:3x | R3-8（候选 base fee 取头 N 自身，sender 缺失即 fail-closed）→ 独审 #5 ACCEPT_WITH_FINDINGS（R38-SF-1 健康闸）→ R3-9（sender 模式健康线程未轮询过即 UNKNOWN）→ #5b 全关 | `reports/R3-8-RUST-TEST.md`、`R3-9-RUST-TEST.md`、`R3-REVIEW-5.md` |
| 22:57 | **最终 readonly 包 `g32s-20261018T225742Z` 冻结**（一级三次独立重编逐字节一致；release 242/2/2；影子 256/256 对 R2-VERIFY-3；交叉测试 PASS） | STATUS |
| 23:4x–05:1x | 终审记录工具、证据重出工具（new-dir `evidence-r3/`）、独审 #6（R6-SF-1 合成评审可绑进正式记录）→ 修 → #6b 全关；一级资金 A 审 ACCEPT_WITH_FINDINGS | `R3-REVIEW-6.md`、`T1P-LEVEL1-FUNDS-A-AUDIT.md`、`T1P-FUNDS-INVARIANTS.md` |
| 10/19 04:00 | **用户同意 → g32r→g32s GO（rc=0）**；1050/1050 头 `basefee_source=head` | STATUS |
| 04:06 | **用户同意 → `chmod 700 /home/ubuntu/ohio_research` + 生产扩展账本 genesis**（`extension-ledger.jsonl` `4e62e472…`，next_nonce 320） | STATUS |
| 04:2x | agy 写 readonly 评审初稿（一次达标，数值一级已核） | agy 工作树 `t1p-readonly-review/READONLY-REVIEW-T1P.md` `c269f8e0…` |
| 04:4x–05:0x | 用户交授权原文；第 10 条先写"首笔即停"，后改为 **20 笔 + 代码内置规则自停 + 每笔通知**；顾问挑刺 5 条到位 | `~/Desktop/USER-AUTH-R10.txt` sha `6d9ee72b…`；`reports/ADVISOR-T1P-GOLIVE.md` |
| 05:13 | 用户要求：主研究分支推 GitHub（901 提交，扫描无密钥/大文件）；一次性任务分支不推 | STATUS |

**被用户批评（必须吸取）**：本轮整夜没按指示优先用 agy、没找顾问，全派 Claude Opus/Sonnet 子代理并亲自复跑，token 成本高。记忆 `feedback-t1p-agy-advisor-rebuke`。

---

## 2. 当前实盘机状态（2026-10-19T06:10Z 实测）

- `ubuntu@18.188.1.151`（key `~/.ssh/aws-rh.pem`）
  - g32s 影子 **PID 3889080**，exe `d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4`，`--mode sender --sender-readonly --max-block-slack 1 --fullexec 0`，运行目录 `g32s-20261018T225742Z/runs/20261019T040051Z`
  - 监护 3890150（`monitor_first10_r2.py`）、日志器 3889780、签发器 3890533（IDL，`--readonly`）、Base S0 3696337（未触碰）
  - tmux `c2liq-g32s-r/-watch/-issuer-20261019T040041Z`
  - 9642/8548 **各 1**；磁盘 58%；事件文件约 122 MB（约 58 MB/h；2048 MiB 上限约 10/20 15Z，撞上后非 would-send 行静默丢弃、进程不退出）
  - 巡检/日志器 `B=` 指 g32s（`.g31h.bak`、`.g32r.bak` 均在）
  - `/home/ubuntu/ohio_research` **0700**（10/19 04:06Z 由 0775 改；回退 `chmod 775`）
- 账本：原生 `rh-native-wei-ledger.jsonl` `b1a09072…`（11 行）；**生产扩展账本** `t1m-first-round-20261018/extension-ledger.jsonl` `4e62e472…`（1 行 genesis，0600）；readonly 账本 `73e782e6…`（未写）
- staging：runtime-config `beb54bd3…`、证据清单（readonly 用）`2fce78d9…`；盒上**无 ART 仓库**（有 git 2.53）
- 链上：nonce `0x140`（320），余额 `0x662bf7e34871b`
- 回退：`PATROL_CRON_PAUSED=1 bash /home/ubuntu/ohio_research/g32s-20261018T225742Z/t1p-cutover-g32s.sh ROLLBACK`（先删巡检 cron）

> 硬线：实盘机与节点机对官方 feed 各只能 1 条连接；**实盘机上任何新开的 8548/9642 连接都会被监护判重复并杀影子**。子代理/agy 一律不给实盘机访问。

---

## 3. 关键产物（sha）

| 产物 | 位置 | sha256 |
|---|---|---|
| 最终 Rust 二进制（aarch64 musl） | W3 `staging-r3/frozen-r3-9/g2-live-shadow` | `d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4` |
| r2 候选摘要（bin + 41 Python） | — | `3a38ba1edcc08ac74035cd24be5d759dc128fe1e64bed6ea55bd7f6a3dcfcb0e` |
| readonly 包（已上盒、在跑） | W3 `staging-r3/out/g32s-20261018T225742Z.tar` | `c36408aded4784b61e980bc11786cf9b13640c0682567676b2b045a0aaec9b4e` |
| 源码清单（307 项） | W3 `staging-r3/R39-SOURCE-MANIFEST.sha256` | `72cc026a79ad0573af14b498a7b639a6757077b357870eeb4ae8c1705985197d` |
| dep-file（R3-9 构建） | W3 `target-aarch64-r3-9/aarch64-unknown-linux-musl/release/g2-live-shadow.d` | （freeze 会核 target=bin sha） |
| 源码 | W3 `worktree/rh_preexec/src/`：g2_sender `21f25e8e…`、g2_stage_a_runtime `143b958a…`、bin/g2_live_shadow `4c63b3cc…`；`python/g2_reconcile.py` `a7d5ef90…` | — |
| staging-r3 工具 | cutover `87fe5579…`、freeze `572086d6…`、g32_configs `00ddaa90…`、g32_final_record `c964ae1a…`、g32_regen_evidence `fb731046…`、monitor_live_r3 `20a0570b…`、deploy-params `ea96bc10…`（live 证据钉值仍为占位） | harness 229/229 |
| **用户授权原文 R10** | Mac `~/Desktop/USER-AUTH-R10.txt`（1641 B，UTF-8） | **`6d9ee72b7bb1fa606ce869753164ec0e9c84c07c5c7cb52e1b7eab92c1f20da3`**（用户给出，一级复算一致；旧 `f9c83df7` 作废） |
| 评审原件 | W3 `reports/`：R3-REVIEW-4/5/6、T1P-LEVEL1-FUNDS-A-AUDIT、T1P-FUNDS-INVARIANTS、ADVISOR-T1P-GOLIVE；agy `READONLY-REVIEW-T1P.md` | 拷贝于 ART `ops/c2/liq/reviews/T1P-20261019/` |
| 盒上 staging 本地镜像 | W3 `box-mirror-20261019/home/ubuntu/ohio_research/` | 逐文件与盒上一致（06:10Z 前未变） |
| 备用：首笔即停账本监护 | agy 工作树 `t1p-live-first/monitor_live_first.py` | `8319647d…`（19/19；用户改为 20 笔后不接入） |

---

## 4. 用户授权（原话，仍有效）

1. 10/19 04:4xZ："**我明确同意：would-sign 出现后，由你按 README-CUTOVER-R3 S2.0b–S2.3 依次上传 evidence-r3/、g32L 包、我的授权原文文件、ART 仓库 bundle（盒上克隆）、终审记录，全部只新增文件、不覆盖、不停任何进程，然后跑实盘 DRY；实盘 GO 由我本人敲。**"
2. 授权原文 R10 第 10 条："本批最多 20 笔；按代码内置的回滚、净利、unknown 规则自动停止；每笔成交或回滚后通知我。"→ 实盘监护用 **`--live-monitor live-r3`**；GO 后一级挂只读账本监视，**逐笔通知用户**。
3. 用户选"方案 A"：先等第一个白名单候选在 readonly 走到 would-sign，再上实盘。白名单首单前不动（43 池）。
4. 授权窗口：代码写死 **2026-10-21T19:38:20Z** 截止，不可延长。

---

## 5. 下一步（按顺序）

### 5.0 新会话开工
1. 读本文 + W3 `STATUS-T1P_CN.md` 末尾 20 条 + `staging-r3/README-CUTOVER-R3.md` S2 全文。
2. **只读对账 §2**（PID/exe/端口/账本 sha/nonce/余额/磁盘）。不符先报用户。
3. **立刻重挂**：巡检 cron（每 2 h，命令体照 §2 的 `t1l-check-and-restart.sh` + exe 前缀 `d63597ec43509f0c` + 只出现 `--sender-readonly`）与 **would-sign 只读监视**（脚本 `W3/tools-t1p/watch_wouldsign.sh`，统计 `W3/tools-t1p/ro_stats.py`；逻辑：每 180 s ssh 只读读 g32s 事件文件新增字节，命中 `sender.would_sign=true` / 非 R7 的 sender 拒绝 / 影子消失 / 端口≠1 即退出通知；**绝不新开 8548/9642**）。

### 5.1 would-sign 出现后（已获用户授权，连续执行）
1. 记录该事件原件（整行 JSON + `head_recv_to_would_sign_ns` / `estimated_head_to_sign_done_ns`）→ `readonly_full_path_pass` 先决原件。若仍是 `SIGNING_HEAD_CHANGED`：看 `reject_detail` 子因；顾问意见——约 1/7 是真头变，属设计，不要再修一轮。
2. **派 agy** 补完 readonly 评审第 9 条（would-sign），产出正式评审原件（评审人 ID 避开 todo/sandbox/synthetic/placeholder 子串）。
3. `g32_regen_evidence.py --mode formal --layout new-dir`（README S2.0b-3），把 `CHANGES.json` 的新清单 sha 填进 `deploy-params.json` `variants.live.pinned_sha256_override.evidence_manifest`。
4. 冻结 g32L（S2.1）：`--binary staging-r3/frozen-r3-9/g2-live-shadow --binary-sha d63597ec… --source-manifest R39-SOURCE-MANIFEST.sha256 --dep-file W3/target-aarch64-r3-9/…/g2-live-shadow.d --old-pkg /home/ubuntu/ohio_research/g32s-20261018T225742Z --old-bin-sha d63597ec… --old-kind g32s --old-pkg-local staging-r3/out/g32s-20261018T225742Z --expect-r2-digest 3a38ba1e… --live-monitor live-r3`。
5. ART 记录：**不要整仓上盒（1 GiB）**。建独立小仓库只放 ART 记录与原件 → `g32_final_record.py art` → 逐字节提交 → `git bundle` → 上盒克隆到新目录 → 同一 commit `git fetch` 回 ART 存独立分支 → `record --art-commit <40 位>`（`--auth-file ~/Desktop/USER-AUTH-R10.txt=<盒上新路径> --auth-sha256 6d9ee72b…`，先决三项：readonly_full_path_pass、independent_review_accept（#4/#5/#5b/#6/#6b）、level1_funds_review_accept）。**终审记录必须晚于授权原文 mtime（13:05:29+0800）且在证据上传之后出。**
6. 上盒（只新增）：`evidence-r3/`、g32L tar（核 sha、`sha256sum -c`）、授权原文、ART bundle 克隆、终审记录与 `final-level1-r3/`。
7. 实盘 DRY（S2.3）：先普通 DRY，再 `LIVE_AUTH_FILE=… LIVE_AUTH_SHA256=6d9ee72b…` DRY，再 `PRECHECK_SUBMIT_URL=1` DRY（只发 1 个只读 eth_chainId）。全 OK。
8. 暂停巡检 cron，把 S2.4 的 GO **一行逐字命令**交用户本人敲。附"信息轮"说明（顾问 #5）：首笔三结局——赢 / 被抢 status 0 损 ≤1e14 / 太慢 BLOCK_TOO_HIGH 损约 1e12。
9. GO 后：核 submitted → settled、nonce 321、余额差 = 实费、ArbExecutedN 事件；**每笔成交或回滚通知用户**；巡检 cron 改指 g32L 后重挂。

### 5.2 并行（非资金类，**全部先派 agy**）
- 白名单扩展预备（首单后用）：两高频池 `0xe2b46c905e12ab8e2f864e4821a4325884c1b126`、`0xc6bcc95043dc48c204bb2d57fb264a10efe0a607` 涉及的新代币做 D′ 差分转账模拟零税证明（两方向，参照 T1L `t1l-tax-sim-evidence-20261018/` 做法），池/代币代码哈希与代理类型；首单前**不动** `approved_v3_pools`（R10 第 5 条钉死 cce613ae）。
- 下一次二进制修订顺带：S:797 私钥十六进制副本清零、R39-N-1 paused/basefee 读写顺序、fullexec 路径 basefee、`OLD_KIND=g32L` 换装支持。

---

## 6. 工作方式（用户定，必须遵守）

- **agy 优先**（降 token 成本）：`gemini-3.8-flash` `high`，用前台包装 `W3/tools-t1p/agy2-fg.sh`（即 `ART/ops/c2/bin/agy2` 去掉 `nohup … &`）在 `run_in_background` 下跑；工作树须是 `wt-*` 下的 git worktree。同任务 2 次不达标或被分类器拦才升 Claude（Haiku/Sonnet/Opus 按难度），并先告诉用户。
- 一级只做构思/派发/验收：**核哈希 + 读原始日志**，不亲自整套复跑。
- 关键决策先问顾问会话"Fable 独立挑刺：第一单赚钱路线自审"（≤5 行 + 文件路径）。
- 任务说明必须写：禁止 rm -rf/任何删除；不连实盘机/不新开 8548/9642；不读钥。
- 对实盘机的远程写（scp/GO/ROLLBACK/chmod 等）会被分类器拦，须有用户本轮原话同意；§4 第 1 条已覆盖 S2 上传与 DRY。
- 全程中文汇报；"跑通一单"≠"赚到第一笔钱"。

---

## 7. 本轮关闭记录（06:1xZ）

**已关**：本会话巡检 cron `638d793d`、would-sign 后台监视（`W3/tools-t1p/watch_wouldsign.sh`）；本会话全部子代理均已交付结束（Rust FIX3/R3-8/R3-9、Python FIX3、打包、独审 #4–#6b、资金不变量）；agy 两次任务已结束。
**保留（不要动）**：实盘机 g32s 影子 3889080、监护 3890150、日志器 3889780、签发器 3890533、Base S0 3696337 及其 tmux；amd-mi50 `/data2/t1p-*`；W3 全部；agy 工作树。
**风险**：关闭到新会话重挂之间没有会话侧巡检；影子按设计不自动重启（监护、日志器在）。
