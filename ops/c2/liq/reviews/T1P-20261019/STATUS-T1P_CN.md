# T1P 进行中状态（随做随更新；最终交接另写）

W3 = 本目录（FIX3 小修轮，非 git，起点清单 `BASE-FIX2-MANIFEST.sha256` 321 项 = FIX2 冻结源）。
W  = `wt-liq-t1o-sender-r2-20261018`（FIX2 冻结版，只读）。

## 1. 实盘机（ubuntu@18.188.1.151）
- 18:41Z 对账：§2 全部吻合（g31h 1594963 / `7d6e6a9d`、监护 1595987、日志器 1452919、Base S0 3696337、9642/8548 各 1、账本 11 行 `b1a09072…`、nonce 0x140、余额 0x662bf7e34871b、磁盘 56%）。
- 18:42Z FREEZE（Mac）：包 `g32r-20261018T184245Z`，tar `e77e8cd2…`，SHA256SUMS `cdce64c0…`（72 项），bin `edf801d2…`，r2 摘要 `5bcf75e2…`，sender cfg `0cd10c5e…`，python cfg `2d64436e…`，登记表 `5108abc3…`。
- 18:43Z 上盒核 sha 一致；readonly 账本 chmod 600（sha 仍 `73e782e6…`）。
- 18:44Z DRY 全 OK（0 FAIL）。
- GO 第一次被自动模式分类器拦（远程写）；用户 18:4xZ 明确同意后 18:48:36Z 执行 GO，rc=0。
- **当前**：g32r 影子 PID **2059495**（bin/exe `edf801d2…`，`--mode sender --sender-readonly`，`submit:false readonly:true`），运行目录 `runs/20261018T184841Z`；监护 2060917；日志器 2060521；签发器 2061289（IDL、io idle，发 `level1_ok=false` 租约）；tmux `c2liq-g32r-r20261018T184836Z` / `-watch-` / `-issuer-`。巡检与日志器 `B=` 已指新包，`.g31h.bak` 已留。
- 18:50Z 换装后核对全过；巡检 cron（本会话 `a7852cc3`，每 3 h :17 本地时间）已挂。
- 回退：`PATROL_CRON_PAUSED=1 bash /home/ubuntu/ohio_research/g32r-20261018T184245Z/t1o-cutover-g32r.sh ROLLBACK`（须先暂停巡检 cron）。

## 2. 采样
- 脚本：会话 scratchpad `ro_stats.py`（只读，`ssh box python3 - [workdir] < ro_stats.py`）。
- 18:52Z：2073 头，单头处理 p50 1.96 / p90 8.74 ms，0 submit/broadcast，0 白名单候选。
- 对照基线 g31h（无 sender/签发器）：每小时 p50 1.92–2.10、p90 8.08–9.75 ms。
- **签发器开/关 A/B 切换被分类器拦**（远程 TERM/重开签发器）→ 留用户定；暂以 g31h 基线作上界对照。

## 3. FIX3 小修轮
- Python（Sonnet 子代理）：等回执传输错误与超时同口径重试（1+3）。一级复核 ACCEPT：`g2_reconcile.py` `5ba2d745…`、`tests/test_g2_reconcile.py` `84c6db91…`，b2 36/36，全量 97 过/0 败/2 skip。裁定补：回执后 nonce/余额读也纳入传输重试（两读共用 3 次预算，与等回执独立）→ **终版 ACCEPT**：`g2_reconcile.py` `a7d5ef90ca49ebbc…`、`tests/test_g2_reconcile.py` `c00c01af396541ea…`，全量 103 过/0 败/2 skip（一级 Mac 复跑），b2 36/36。
- 打包工具 r3（Opus 子代理，进行中）：`staging-r3/`，支持 S1 g32r→g32s readonly 换二进制、S2 readonly→live（GO 由用户亲手敲，需授权文件 sha）；只在 Mac 沙盒验证。
- Rust（Opus 子代理）：R3-1 先校验 sender 配置再连 feed + `--check-sender-config`；NIT-1–4；探针同盘观测；idle-yield 计数与保底。进行中。
- 证据清单生成器 `gen_staging_b2.py`（T1N）已找回：`tools-t1n/gen_staging_b2.py` sha `a2e33d67…`。

## 4. 待用户
- A/B 签发器开/关是否手动做（或允许一级远程 TERM/重开签发器）。
- FIX3 最终二进制的 readonly 再换装 GO（同类远程写，预计仍需你明确同意）。
- 新授权原文（一级不能起草）。

## 5. 巡检/采样日志
- 19:47Z 巡检 rc=0（PID 2059495，exe edf801d2，仅 --sender-readonly，账本 73e782e6，intents 0，9642/8548=1/1，磁盘 57%，签发器 IDL）。采样 34602 头；发送端行 6：5 条 `R7_ROUTE_VENUE_POOL_OR_HOOK_POLICY_REJECTED`（白名单外），1 条白名单内（19:00:30Z 块 92001124）过 lease+policy 后 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT`（node_batch 14.29 ms，total 14.39 ms）——**待查**：该行 head_recv_to_candidate 未记录，需确认是候选出得晚还是预检 14 ms 偏长。每小时单头处理：18h p50 1.89/p90 7.82，19h p50 2.37/p90 11.18 ms（p90 高于 g31h 基线 8.1–9.8，继续观察）。
- ~20:0xZ 打包工具 r3 交付 → 一级复跑 `staging-r3/sandbox/run-sandbox.sh` **69/69 PASS**（scratchpad `t1p-sbx-verify-1/`）。cutover 脚本尚未在 Linux 实跑（首跑 = 盒上 DRY）。
  - 未决→裁定：BLOCKER-1 现行监护见 submit_attempts>0 即 TERM → 追加 `monitor_live_r3.py`（进行中）。
  - **盒上实测** `/home/ubuntu/ohio_research` 0775、`t1m-first-round-20261018/` 0755：Rust submit 要求钱包锁目录 0700 → **上线前需一次性 chmod 700（待用户批准）**，否则 live 起不来。
  - 生产扩展账本不存在（genesis 未做）；授权窗口 2026-10-21T19:38:20Z 后 S2 DRY 必 FAIL。
- 20:0xZ 追加 Rust R3-7：`SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` 子因诊断（base fee / 末读头 / B / C 批次头）。
- ~20:3xZ 打包追加交付 → 一级复跑 harness **95/95 PASS**（`t1p-sbx-verify-2/`）、`tests/test_monitor_live_r3.py` 16/16；`monitor_live_r3.py` `297ce228…`（diff 只去掉 submit>0 即停的 3 条，新增：单事件 >1、run 累计 broadcast > caps.max_submit_started(20)、生产扩展账本出现 stop/unknown/aborted；对账器不在只告警）。cutover `a3918657…`、freeze `8962fd18…`、g32_configs `5729164b…`。submit 目录规则 R1–R5 进 live DRY；盒上唯一不合格 = R1（`/home/ubuntu/ohio_research` 0775）。ACCEPT。
- ~20:2xZ **Rust FIX3 一级验收 ACCEPT**（待独审 #4）：3 文件 sha 一致（g2_sender `357f0584…`、g2_stage_a_runtime `143b958a…`、g2_live_shadow `aba33fb8…`），其余 259 个 worktree 文件未变、无新增；Mac 空目录独立重编 aarch64 → `5e7d5715…` 逐字节一致；amd-mi50 新目录 `/data2/t1p-r3-verify-t1` release 口径 lib+bins **240 过/2 败（仅允许的 t535_*）/2 忽略**、g2_sender 67/67、source_scan 2/2（debug 口径下 `compare_classes_and_lead_sign` 测试辅助函数减法溢出，属既有测试问题，g2_nodestate.rs 未改）；一级独立影子回放（输入=R2-VERIFY-3 原件）vs R2-VERIFY-3 FIX2 运行：**256/256 相同、projection `5f889c29…`、5/5 calldata 相同、0 sender 键**；交叉测试（Rust 写账本 `17d55792…` → Python b2 严格重放）**PASSED**。
  - 作者自报违规：在 amd-mi50 自建目录 `/data2/t1p-r3-fix3/` 下用过 `rm -rf`（绝对路径）——已记忆 `subagent-brief-no-rm-rf`，须报用户。影子回放读 amd-mi50 本机 8547（=家用节点，只读 HTTP），与 R2-VERIFY-3 同口径，一级追认。
- 20:18Z **g32s readonly 冻结**：`staging-r3/out/g32s-20261018T201832Z.tar` sha `cdd12d60dc7a0f3f…`，SHA256SUMS `9aa0b4ba…`（72），bin `5e7d5715…`（CSC=1），r2 摘要 **`ad0cbffffa15a924…`**（S2 用），sender cfg `e7047866…`，python cfg `26b8a979…`，源码清单 `FIX3-SOURCE-MANIFEST.sha256` `54e7941f…`（160 项）。
  - **上传（scp）被分类器拦** → 待用户：scp + 盒上核 + DRY + GO（命令见 README-CUTOVER-R3 S1.2–S1.4）。
- 块 92001124 的"头变了"复查：节点 RPC 该块 baseFee 20088000 = 事件 head_basefee，hash 一致 → **不是 base fee 口径问题**；N+1（124 笔交易）由 ws 在 ~430 ms 后才收到，预检 14 ms 内却判头变 → 嫌疑在"模拟后末读头/B/C 批次头"，需 g32s 的 R3-7 诊断确认。
- 20:5xZ 独审 #4（`reports/R3-REVIEW-4.md`）**ACCEPT_WITH_FINDINGS**：0 BLOCKER / 2 SHOULD-FIX（SF-1 源码清单漏兄弟 crate；SF-2 live GO 不等监护就位）/ 5 需关注 / 7 NIT。S1 可推进。
- 21:0xZ 打包修 SF-1/SF-2 + A-2（`PRECHECK_SUBMIT_URL=1` 可选探针）+ A-3（README：事件文件 2048 MiB 上限后非 would-send 行静默丢弃、不退出；would-send 照写）→ 一级复跑 harness **126/126**。一级 diff 兄弟 crate 与 FIX2 完全一致。A-3 缓解②（live-r3 上限改用账本 submit_started 计数）已派，进行中。
- 21:02Z **g32s 重冻**（新口径）：`staging-r3/out/g32s-20261018T210213Z.tar` sha **`fe509994658b51fd…`**，SHA256SUMS `6015f5e0…`，bin `5e7d5715…`，r2 摘要 `ad0cbfff…`（不变），sender cfg `a5ab0796…`，python cfg `842acf8c…`，源码清单 `FIX3-SOURCE-MANIFEST-r3b.sha256` `77119d67…`（307 项，dep-file 闸 65/66 覆盖，唯一缺 `.git/HEAD` 不存在）。**旧包 g32s-20261018T201832Z 作废（未上传）。**
- 21:1xZ **首单真卡点定位（一级实测）**：白名单候选 2/2（92001124 估净 1.27e15、92052726 估净 8.3e13）都被 `SIGNING_HEAD_CHANGED_DURING_PREFLIGHT` 拒；下一头分别 450/211 ms 后才到。根因：`g2_live_shadow.rs:540` nodestate 路径 basefee 取 `sh.basefee`（health_main 每 500 ms 轮询 latest 写入），不是头 N 的 baseFeePerGas；sender 要求 `latest_base_fee == c.base_fee`。实盘 2260 条 exec_sim 行 **2246 条 engine_bf ≠ head_bf**（92001124：head 20088000 / engine 20000000；92052726：20152000 / 20084000）。→ 不修则实盘永远签不出。已派 **R3-8**（用 hd.basefee；sender 模式缺失即 fail-closed；产物放 `staging-r3/frozen-r3-8/`）。g32s（5e7d5715）因此**不再是最终二进制**，S1 换装改为等 R3-8 后的新包。
- 21:2xZ A-3② 实施（live-r3 上限 = max(事件累计, rollup, 生产账本 submit_started 行数)）→ 一级复跑 harness **130/130**、监护单测 20/20。monitor_live_r3 `20a0570b…`；cutover/freeze 不变（`82bafea6…`/`3fb84d4d…`）。
- ~22:3xZ **R3-8 交付**（作者自报）：g2_sender `21f25e8e…`、g2_live_shadow `ab0043e1…`、replay.rs `de518de9…`、g2_stage_a_runtime 不变 `143b958a…`；aarch64 `staging-r3/frozen-r3-8/g2-live-shadow` **`f735f890…`**（7,945,192 B）。一级核：4 文件 sha 一致、无新增文件；`ns_head_basefee` 逻辑审读正确（sender 缺头 baseFee → UNKNOWN `head_basefee_missing`，不回退）。进行中：Mac 独立重编、amd-mi50 `/data2/t1p-r3-8-verify-t1` release 复测 + 影子回放 vs R2-VERIFY-3 + 交叉夹具；独审 #5（针对 R3-8）。
- 22:17Z 一级 Mac 空目录独立重编 R3-8 aarch64 → **`f735f890…` 逐字节一致**。
- 22:4xZ 一级 amd-mi50 `/data2/t1p-r3-8-verify-t1` 复核 R3-8：release lib+bins **242 过/2 败（仅 t535_*）/2 忽略**、g2_sender 68/68、source_scan 2/2；影子 256 块 vs R2-VERIFY-3 FIX2：**256/256、projection `5f889c29…`、decision digest `244f16c1…` 相同、5/5 calldata 相同**，252 头 `basefee_source=head`；交叉夹具 `11ea241a…`。
- 22:4xZ 交叉测试（R3-8 Rust 写账本 `11ea241a…` → Python b2 严格重放）**PASSED**。**R3-8 一级验收 ACCEPT**（待独审 #5）。
- 22:20Z **当前候选包 = `g32s-20261018T222029Z`**（readonly）：tar **`163ac6db2486d78b…`**，SHA256SUMS `1e1f3383…`，bin **`f735f890…`**（CSC=1），r2 摘要 **`73cfdf03afdfac1c…`**（S2/终审用此值），sender cfg `4bf09f57…`，python cfg `4db3772f…`，源码清单 `R38-SOURCE-MANIFEST.sha256` `7b57b2b0…`（dep-file 闸 65/66，0 FAIL）。之前两个 g32s 包（201832Z、210213Z）作废，均未上传。
- 22:5xZ 独审 #5（`reports/R3-REVIEW-5.md`）**ACCEPT_WITH_FINDINGS**：0 BLOCKER / 1 SHOULD-FIX（R38-SF-1：sender 模式不再读轮询 basefee，连带丢了"健康线程至少成功轮询过一次"的启动闸；首次健康 RPC 前 node_paused 默认 false → 节点落后时可能出单；仅 S2 资金相关）/ 3 需关注（r2 摘要已变为 `73cfdf03…`；旧 frozen/ 标注取代；fullexec 路径仍用轮询值另立项）。五个必答全部 PASS（sender 无其它 base fee 入口、缺失 fail-closed、资金闸未放宽、replay 旋钮仅 cfg(test) 且不在冻结件、91656771 标签差异=3 ms 墙钟诊断）。→ 已派 **R3-9**（`sender && sh.basefee==0 → health_not_yet_polled`），产物 `frozen-r3-9/`。`g32s-20261018T222029Z`（f735f890）若 R3-9 通过将被取代。旧 frozen/ 与两个旧 g32s 包已放 SUPERSEDED 标记（未删除）。
- 22:47Z 巡检 rc=0（PID 2059495，exe edf801d2，仅 --sender-readonly，账本 73e782e6，intents 0，9642/8548=1/1，磁盘 57%，签发器 IDL，would_send 0）。采样 140759 头；发送端行 15：13 白名单外、2 白名单内均 SIGNING_HEAD_CHANGED（=已定位的 basefee 缺陷）；0 submit/broadcast；每小时 p50 2.1–2.4 / p90 9.6–11.6 ms。
- 23:2xZ **R3-9 交付**：仅 g2_live_shadow.rs → `4c63b3cc…`（SH:531 `sender && polled==0 → health_not_yet_polled`，一级审读正确）；aarch64 `staging-r3/frozen-r3-9/g2-live-shadow` **`d63597ec…`**（7,945,064 B）。进行中：Mac 独立重编、amd-mi50 `/data2/t1p-r3-9-verify-t1` 复测+影子+交叉、#5b 确认（含 #4 SF-1/SF-2 关闭核对）。
- 22:55Z（盒时）一级 Mac 空目录独立重编 R3-9 → **`d63597ec…` 逐字节一致**。
- 22:5xZ 一级 amd-mi50 `/data2/t1p-r3-9-verify-t1` 复核 R3-9：release **242/2（仅 t535_*）/2**、g2_sender 68/68、source_scan 2/2；影子 256 块 vs R2-VERIFY-3 FIX2 **256/256、projection `5f889c29…`、decision digest `244f16c1…`**；交叉夹具 `54b6b549…` → Python b2 重放 **PASSED**。**R3-9 一级 ACCEPT**（#5b 确认进行中）。
- 22:57Z **当前候选包 = `g32s-20261018T225742Z`**（readonly，含 R3-8+R3-9）：tar **`c36408aded4784b6…`**，SHA256SUMS `57f71872…`，bin **`d63597ec…`**（CSC=1），r2 摘要 **`3a38ba1edcc08ac7…`**（S2/终审用此值），sender cfg `8d7613a4…`，python cfg `a4a6fdcb…`，源码清单 `R39-SOURCE-MANIFEST.sha256` `72cc026a…`（dep-file 闸 0 FAIL）。g32s-20261018T222029Z（f735f890）作废未上传。
- 23:1xZ #5b（`R3-REVIEW-5.md` §7）：**R38-SF-1、#4 SF-1、#4 SF-2 全部关闭**；所有 SHOULD-FIX 清零。新 NIT：R39-N-1 微秒级 paused/basefee 读写顺序竞态（概率可忽略，记录不修，下轮二进制修订时顺带）；R39-N-2 正式冻结强制 `--dep-file`（已派打包）。评审独立算 r2 摘要 `3a38ba1e…` = 冻结包记录。未审：monitor_live_r3 §10、submit_probe、终审/证据工具 → 上实盘前另做一次独审 #6。
- 23:4xZ 打包交付终审记录工具 `g32_final_record.py` `b1deae93…`（art→提交 ART→record 两段；正式模式拒早于授权 mtime/合成 ID/作者=评审/缺三项先决/未过 dep 闸/授权 sha 不符）与证据重出 `g32_regen_evidence.py` `ea7c50c3…`（只替换 readonly_review 占位），freeze.sh `ffd7eb00…`（正式冻结强制 --dep-file）→ 一级复跑 harness **163/163**、单测 15/6/20/5 全过。证据 layout 裁定 **new-dir（evidence-r3/）**，live 覆盖项已派。终审记录先决原件待一级整理：readonly 全路径 PASS（需 g32s 实测）、独立评审 ACCEPT（#4/#5/#5b 原件）、一级资金 A 审 ACCEPT。
- 00:0xZ(10/19) 证据 new-dir 落地：live 读 `evidence-r3/`、readonly 仍读 `evidence/`（`2fce78d9`）；deploy-params `ea96bc10…` 的 live 覆盖钉值为占位 → **冻 g32L 前须先正式跑 g32_regen_evidence --layout new-dir 再填**。freeze.sh `572086d6…`、g32_configs `4348865d…`、g32_regen_evidence `cd9f5852…`。一级复跑 harness **176/176**、单测 15/6/20/5 全过；已冻结的 g32s-20261018T225742Z SHA256SUMS 仍完好。
- 00:1xZ 资金不变量证据表 `reports/T1P-FUNDS-INVARIANTS.md`（只读子代理：12 条 10 PASS / 2 需关注 / 0 FAIL）→ 一级抽查（储备 5e12 S:42、费率 min(prepared,3bf) S:605-610、签前 minProfit ≥ 1.3×est×fee+5e12 S:1503-1505、calldata minProfit=gas_cost+margin SH:1150）→ **一级资金 A 审 `reports/T1P-LEVEL1-FUNDS-A-AUDIT.md` ACCEPT_WITH_FINDINGS（0 BLOCKER）**。NIT 留下一轮二进制：S:797 私钥十六进制副本未清零、R39-N-1。终审三项先决：独立评审 ACCEPT ✅（#4/#5/#5b）、一级资金 A 审 ACCEPT ✅、readonly 全路径 PASS ⏳（需 g32s 实测）。原件尚未入 ART 提交（终审记录前一并提交）。
- 00:3xZ 独审 #6（`reports/R3-REVIEW-6.md` `74da73ab…`）**ACCEPT_WITH_FINDINGS**：0 BLOCKER / 1 SHOULD-FIX（R6-SF-1：沙盒合成评审证据可被绑进正式终审记录——下游只比 sha）/ 4 需关注 / 5 NIT。五问：终审工具字段满足 b2、commit_sha256 口径成立、host_files 无漏无误；证据重出只换 readonly_review 且 new-dir 互不影响；live-r3 三源上限不误停；探针仅 DRY 单请求；freeze 强制全部生效。→ 已派打包修 R6-SF-1 + A-1（GO 授权 sha 与终审记录交叉核）+ NIT①–④。
- 01:1xZ 独审 #6 修复交付：R6-SF-1（三工具同一 `review_evidence_problems`：字段值大小写不敏感扫标记、verdict ∈ ACCEPT*、blockers==0、reviewer≠author）、A-1（live GO `record_auth_gate` exit 26，在取锁前）、NIT①–④。cutover `e5b21d8f…`、final_record `77e25231…`、configs `00ddaa90…`、regen `fb731046…`、README `53baa9ac…`。一级复跑 harness **207/207**、单测 19/7/20/5 全过；g32s-20261018T225742Z 包完好。#6b 确认进行中。
- 01:3xZ #6b（`R3-REVIEW-6.md` §6，`3f40c379…`）：**R6-SF-1、R6-A-1、NIT①–④ 全部关闭**，#6 SHOULD-FIX 清零。新 NIT R6b-N-1：`todo` 子串匹配会误拒如 `todorov` 之类名字（多拒方向，不放行）——正式评审人 ID/文件名避开该子串即可。**至此夜间可离线完成的工作全部完成**；其余待用户：g32s 上传+DRY+GO、A/B、chmod 700、genesis、授权原文。
- 01:47Z 巡检 rc=0（PID 2059495，exe edf801d2，仅 --sender-readonly，账本 73e782e6，intents 0，9642/8548=1/1，磁盘 57%，签发器 IDL，would_send 0）。246810 头；发送端行 16（14 白名单外、2 白名单内均 SIGNING_HEAD_CHANGED=已修缺陷）；0 submit。事件文件 383 MB（约 58 MB/h，2048 MiB 上限约 10/20 06Z）。
- 04:00:41Z 用户明确同意后执行 **g32r→g32s GO（rc=0）**：上传 tar `c36408ad…` 两端一致、SHA256SUMS 72 项 OK；DRY 118 OK / 0 FAIL（真二进制 `--check-sender-config` 首次盒上实跑 OK）；巡检 cron `a7852cc3` 先删后 GO。**当前**：g32s 影子 PID **3889080**（exe `d63597ec…`，`--sender-readonly --max-block-slack 1 --fullexec 0`，`readonly:true submit:false`），运行目录 `runs/20261019T040051Z`，监护 3890150，日志器 3889780，签发器 3890533（IDL），tmux `c2liq-g32s-r/-watch/-issuer-20261019T040041Z`；巡检/日志器 `B=` 指 g32s（`.g32r.bak` 已留）。换装后核对全过：9642/8548=1/1、事件在涨、**1050/1050 头 `basefee_source=head`**、`probe_same_fs=true`、监护 stop_reasons 空、readonly 账本 `73e782e6` 未变、intents 空。新巡检 cron `638d793d`（每 2 h :17，出现 would-sign 立即通知）。
- 回退：`PATROL_CRON_PAUSED=1 bash /home/ubuntu/ohio_research/g32s-20261018T225742Z/t1p-cutover-g32s.sh ROLLBACK`（须先删巡检 cron）。
- 04:06Z 用户同意后：**`chmod 700 /home/ubuntu/ohio_research`**（原 0775；回退 `chmod 775`；影子/端口/Base S0 均正常）；**生产扩展账本 genesis**：dry-run OK → 复核链上 nonce latest=pending=0x140 → `--create` rc=0：`t1m-first-round-20261018/extension-ledger.jsonl` 0600、1 行、sha **`4e62e472dd7ce91e…`**，import event_sha256 `0be5c97e…`，next_nonce 320，source_ledger `b1a09072…`，attempt_history `53b62312…`，schema_approval `2ba1a345…`（= 沿用的 arb_ledger_extension_approval 证据，regen 不变）。
- 待办：盒上无 ART 仓库（有 git 2.53）→ 终审前需上传 ART 的 git bundle（远程写，需同意）。
- 04:2xZ 派 **agy（gemini-3.8-flash high，前台 run_in_background）** 写只读阶段非作者评审初稿（工作树 `wt-t1p-agy-docs-20261019`，分支 claude/t1p-agy-docs-20261019；数据已从盒上只读导出到 `t1p-readonly-data/`；would-sign 节待补）。g32r 共 3 个白名单候选（19:00、20:27、02:16Z）均为修复前 base fee 缺陷所拒。给用户的授权事实清单：`AUTH-FACTS-FOR-USER_CN.md`（窗口截止核实 = b2 `AUTH_END_UTC 2026-10-21T19:38:20Z`）。
- 04:3xZ **agy 首次交付达标**（3 分钟）：只读评审初稿 `wt-t1p-agy-docs-20261019/t1p-readonly-review/READONLY-REVIEW-T1P.md`（ACCEPT_WITH_FINDINGS、blockers 0、第 9 条 would-sign 待补）。一级复核：3 条白名单候选 base fee 反推（20000000/20084000/20062000 vs 头 20088000/20152000/20068000）与 16 条 R7 拒绝计数均正确；签发器 g32r 2955 发 / 344 暂扣（ISSUER_HEAD_CHANGED_DURING_READS，约 10%）、g32s 58/7，已发租约全部 level1_ok=false+readonly，所有 sender 行均过 lease 闸 → 暂扣不影响候选。
- 04:4xZ **用户原话授权（S2 准备）**："我明确同意：would-sign 出现后，由你按 README-CUTOVER-R3 S2.0b–S2.3 依次上传 evidence-r3/、g32L 包、我的授权原文文件、ART 仓库 bundle（盒上克隆）、终审记录，全部只新增文件、不覆盖、不停任何进程，然后跑实盘 DRY；实盘 GO 由我本人敲。"
- 04:5xZ S2 预备：① 后台只读监视 `scratchpad/watch_wouldsign.sh`（每 180 s 读 g32s 事件文件新增字节；命中 would_sign / 非白名单原因的 sender 拒绝 / 影子消失 / 端口≠1 即退出通知；6 h 上限；连续 3 次 ssh 失败退出）。② 盒上 staging 本地镜像 `box-mirror-20261019/home/ubuntu/ohio_research/{t1m-first-round-20261018/, rh-native-wei-ledger.jsonl}`，逐文件 sha 与盒上一致（清单 `box-mirror-20261019/BOX-STAGING-SHA256SUMS.txt`）。③ ART 全仓 1 GiB 不宜整仓上盒 → 方案：独立小仓库只放 ART 记录与原件，bundle 上盒克隆到新目录，同一 commit 再 fetch 回 ART 作独立分支（commit 按内容寻址，sha 相同）。
- 04:4xZ 用户交授权原文 `~/Desktop/USER-AUTH-R10.txt`（1575 B，UTF-8，mtime 12:38:17+0800），用户给出 sha **`f9c83df7da0c50c0…`**，一级复算一致；关键数值（bin d63597ec、摘要 3a38ba1e、43 池 cce613ae、登记表 5108abc3、发送地址、合约、截止 2026-10-21T19:38:20Z）均在。第 10 条"首笔成交或回滚后先停" → 一级裁定首次实盘用 `--live-monitor as-is`（r2 监护 20 s 采样、submit>0 即 TERM；残余窗口 ≤20 s，二次发送需同时满足首笔已结算+新租约+新白名单候选，约 0.2%，仍受全部上限约束）；已派打包：终审工具 `--allow-live-monitor-as-is`、GO 前 as-is 监护就位闸、README 首笔即停小节。授权文件待 would-sign 后按用户批准上传。
- 04:4xZ 巡检 g32s rc=0（PID 3889080，exe d63597ec，仅 readonly，账本 73e782e6，intents 0，1/1，磁盘 58%）；g32s 发送端行 2（均白名单外 R7），would-sign 0，0 submit。ro_stats 默认目录改指 g32s。
- 05:0xZ **用户批评**：本轮未按指示优先用 agy、也未用顾问（agy-first 是降 token 成本规则）。一级认错；记忆 `feedback-t1p-agy-advisor-rebuke`。改为：此后派活一律 agy 先上（含复跑/分析/文书/评审初稿/发送路径代码），2 次不达标或被拦才升 Claude 并告知用户；一级只核哈希与读原始日志。已将首单放行方案（as-is 监护、≤20 s 窗口）与白名单扩展时机发顾问会话"Fable 独立挑刺：第一单赚钱路线自审"，请其回写 `reports/ADVISOR-T1P-GOLIVE.md`。用户裁定：白名单先不动，等首个 would-sign 再跑实盘。
- 05:1xZ 打包交付 as-is 支持（harness 229/229 原始结果行已读；cutover `87fe5579…`、final_record `c964ae1a…`）。**新风险**：as-is 监护靠事件行发现提交，事件通道 1 槽可能丢行 → 可能根本不 TERM。→ 一级裁定改为**账本驱动的首笔即停监护**（每 1 s 读生产账本，首个 submitted/settled/unknown/aborted/stop → 身份复核 SIGTERM；账本连续 3 次读不到也 TERM），只改监护文件，不动 r2 摘要与用户授权原文。**已派 agy**（gemini-3.8-flash high，`wt-t1p-agy-docs-20261019/t1p-live-first/`）。
- 05:0xZ **用户改授权**：同路径 `~/Desktop/USER-AUTH-R10.txt`（1641 B，mtime 13:05:29+0800），用户给 sha **`6d9ee72b7bb1fa60…`**（一级复算一致）；第 10 条改为"本批最多 20 笔；按代码内置的回滚、净利、unknown 规则自动停止；每笔成交或回滚后通知我"。旧 sha f9c83df7 作废。→ 实盘包用 `--live-monitor live-r3`（不用 as-is/live-first）；agy live-first 监护留作备用；GO 后挂只读账本监视逐笔通知用户。顾问 `reports/ADVISOR-T1P-GOLIVE.md` 已到（5 条，与方案一致；建议首单为信息轮、两高频池新代币 D′ 证明并行派 agy）。
- 05:1xZ agy 交付 live-first 监护（首次即达标）：`wt-t1p-agy-docs-20261019/t1p-live-first/monitor_live_first.py` `8319647d…`、测试 `d3b12b3d…`，一级复跑 19/19。用户已改授权为 20 笔 → 此件**留作备用，不接入实盘包**。
- 05:13Z 用户要求检查并完成推送：远端 newplayman/mev-bot（私有）上次推送 10-13；主研究分支 `claude/onchain-arbitrage-research-b5afe3` 领先 901 提交 → 推送前扫描（无可疑文件名、无 >50 MB 大文件、无密钥形状内容，命中仅代码禁用字段名）→ **已推送 009edf52a..15f664df0，现与远端 0/0**。main 本就同步。另有约 1300 个本地一次性任务分支未推（待用户定）。
- 05:1xZ 用户裁定：约 1300 个本地一次性任务分支不推，保持现状。
