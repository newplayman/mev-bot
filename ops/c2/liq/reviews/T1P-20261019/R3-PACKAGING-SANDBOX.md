# R3 打包与换装工具沙盒验证（staging-r3）

> **2026-10-18T20:0xZ 追加（一级 19:5xZ 裁定）**：新增 live-r3 监护和 submit 目录规则 R1–R5，见 §8；当时 95/95。
> **2026-10-18T20:57Z 再追加（独审 #4 的一级裁定）**：修了 SF-1、SF-2，做了 A-2 缓解，记录了 A-3，见 §9；当时 126/126。
> **2026-10-18T21:08:37Z 再追加（一级 20:5xZ 采纳 A-3 缓解 2）**：live-r3 的累计上限改为同时取账本 `submit_started` 行数，见 §10。**最终 harness 结果为 130/130**（scratchpad `sandbox-final-8`），监护单测 20/20。§7 已更新为 staging-r3 **全部**文件的 sha。
> **2026-10-18T23:28:02Z 再追加（文书工具 + 独审 #5b NIT + 一级裁定证据 layout = new-dir）**：终审记录工具、证据重出工具、`--dep-file` 必选、SF1 改用 R3-9 构建、g32L 读 `evidence-r3/`，见 §11。**最终 harness 结果为 176/176**（scratchpad `sandbox-final-11`），单测 15/6/20/5。§7 已更新为 staging-r3 全部文件。
> **2026-10-19T00:09Z 再追加（独审 #6 `reports/R3-REVIEW-6.md` 的一级裁定）**：修了 R6-SF-1（正式记录与盒上 live DRY 都拒绝沙盒/合成的 readonly_review 证据）、A-1（GO 授权必须等于终审记录绑定的那份，exit 26）和 N-1…N-5，A-2…A-4 记入 README §4b，见 §12。**最终 harness 结果为 207/207**（scratchpad `sandbox-final-13`），单测 19/7/20/5。§7 已更新为 staging-r3 全部文件。
> **2026-10-19T04:54Z 再追加（一级裁定：首次实盘用 `--live-monitor as-is`，依据用户授权原文 `f9c83df7…` 第 10 条）**：正式记录的 `--allow-live-monitor-as-is`、GO 的 as-is 监护闸（exit 25）、README S2.7，见 §13。**最终 harness 结果为 229/229**（scratchpad `sandbox-final-15`），单测 20/7/20/5。§7 已更新。

T1P 二级打包执行器，2026-10-18T19:45Z（UTC，盒上时间）。范围：只在 Mac 本机运行，所有产物写在会话 scratchpad。**没有连接实盘机、节点机或任何 RPC/feed，没有 ssh/scp，没有读钥，也没有构造或签任何交易。** W 和 W3 的 `worktree/`、`python/` 都没有改动：sandbox 读的是 W3 源码的快照；staging-r3 前后的 sha 对比确认它没有被写入。

## 0. 一句话结论
- **能用的**：两变体都能 freeze；`check` 在路径映射下 0 FAIL；live preflight（真 b2 代码：`load_authority` 非 readonly，内含 `verify_final_level1_binding`，再加账本严格重放）PASS；任务要求的 5 类负例全部按预期 FAIL；另有 18 个扩展负例、23 个单元测试，以及 9 个基线（负例前后各跑一遍，确认现场已恢复），也全部符合预期。可复跑的 harness 共 **69/69** 符合预期（这是首版；追加后为 95/95，见 §8）。
- **没有验证的**：cutover 脚本本身（DRY/GO/ROLLBACK）还没在任何 Linux 上执行过，因为 macOS 没有 `/proc`、`ss`，`stat -c` 也不可用。这里只做了 `bash -n` 语法检查，以及对脚本里几段关键片段的单元测试。**真正的第一次执行将是盒上 DRY。** 占位二进制是 FIX2 版，没有 `--check-sender-config`，所以 Rust 预检那一段只用模拟 JSON 测过解析器，没有用真二进制跑过。
- **需要你（一级/用户）做的**：
  1. ~~裁定 BLOCKER-1~~：已裁定为 live-r3，见 §8。
  2. ~~核 `/home/ubuntu/ohio_research`~~：已实测为 0775，需要用户批准一次性 chmod 700，见 §8。
  3. 准备 S2 的前置：终审记录及其引用的 ART git 仓库、生产账本 genesis、用户的授权原文文件。
  4. FIX3 源码定稿后，用 `freeze.sh SOURCE-MANIFEST` 生成正式清单。

## 1. 做法（照 README-CUTOVER §1.1 那次的思路，并做得更严）
复跑命令：`bash staging-r3/sandbox/run-sandbox.sh <新空目录>`。本报告对应的两次运行在 scratchpad `sandbox-final-1`（19:40:56Z）和 `sandbox-final-2`（19:45:06Z）。
1. **源码快照**：W3 的 FIX3 执行器在 19:2xZ 期间仍在写 `g2_live_shadow.rs`。第一次直接 freeze 时，freeze 自己检测到源码与清单不符而拒绝（见 §3 N0）。之后改为先把清单所列的 160 个文件 rsync 到 scratchpad，再用 `FREEZE_SRC_ROOT=<快照>` 冻结。
2. **二进制占位**：`W/staging-r2/frozen/g2-live-shadow`（`edf801d2…`，FIX2 版）。W3 源码里已有 `check_sender_config`，占位二进制里没有，所以 auto 模式会拒绝（见负例 N9c），沙盒只能显式给 `--check-sender-config 0`。live 还要加 `--allow-no-check-sender-config`，这一项会记进 FREEZE-RECORD。
3. **两变体都冻结**：先冻 readonly `g32s-*`，旧包取默认的 g32r，并用 `--old-pkg-local` 在本地 g32r 副本上跑 old-check。再冻 live `g32L-*`，旧包是刚冻好的 g32s，`--expect-r2-digest` 用 g32s 的摘要，`--live-monitor as-is`。
4. **路径映射的假盒树**：把 `/home/ubuntu/...` 映射到 `<work>/box/home/ubuntu/...`。放进去的有：
   - b2 staging 本地副本，sha `beb54bd3` 的 runtime-config；
   - 原生账本 `b1a09072`；
   - 两个 tar 解开后的包，各自过了 `sha256sum -c`；
   - 本地 g32r 包的副本；
   - native_wei 按绝对路径读的 6 个 not-submitted 证据文件：在本地 worktree 里按 sha 找到原件后镜像进来，sha 由 harness 和 native_wei 各核一遍。
   `g32_configs.py` 用 `--sandbox-root` 只重定向文件访问，比较仍用盒上的逻辑路径。preflight 沿用 T1N `validate_staging_b2.py` 的进程内重定向。
5. **live 的状态**：
   - "生产账本"直接复制 readonly 账本，因为它本身就是一份合法的 import genesis，绑定同一个原生账本和 attempt-history，再设为 0600。
   - 终审记录是 **SANDBOX-SYNTHETIC**：每个文件都写明了合成。它带一个 scratch git 仓库里提交过的 ART 记录、commit 记录、源码清单、host_files 和 prerequisites，只存在于 scratchpad，目的是让 `verify_final_level1_binding` 走完正路径。
   - 授权文件是 `SANDBOX TEST authorization text`。

## 2. 正例结果（sandbox-final-2）

| 项 | 结果 |
|---|---|
| freeze readonly `g32s-20261018T194508Z` | rc=0。72 个文件，tar `596bf6df…`，SHA256SUMS `6f4c1632…`；r2 摘要 `af07e80a…`（与 g32r 的 `5bcf75e2` 不同，因为 FIX3 改了 `g2_reconcile.py`）；sender cfg `371f47e5…`，python cfg `d483b859…` |
| freeze live `g32L-20261018T194515Z` | rc=0。73 个文件（多出 `g32_live_preflight.py`），tar `c6492297…`，SHA256SUMS `eddafd09…`；r2 摘要与 readonly **相同**，也是 `af07e80a…`（freeze 用 `--expect-r2-digest` 强制核对过）；sender cfg `fddf417d…`，python cfg `977b3c95…` |
| `check --variant readonly` | `{"status":"OK","fails":0}`，85 项 OK。其中包括：readonly 账本 0600、nlink 1、sha `73e782e6`；生产账本 exists=False（仅 INFO）；r2 摘要重算一致 |
| `check --variant live` | 0 FAIL，94 项 OK。(a) intents 为空；(c) 生产账本 0600，哈希链完整，genesis 绑定 b1a09072/53b62312；(b) 0 pending，未 stopped；钱包锁路径为字面值 `probe-wallet.lock`，所在目录 0700；在窗口内；(d) 终审记录的形状和摘要都对 |
| `g32_live_preflight --mode full` | **PASS**：`level1: verify_final_level1_binding OK`，asset_identities=9，ledger_pending=[]，next_nonce=320。跑完后包的 SHA256SUMS 仍然通过，也没有产生 `__pycache__` |
| `g32_live_preflight --mode ledger` | PASS |
| `old-check` g32r / g32s | 都是 OK：类型、目录名、bin sha、SHA256SUMS（72 个文件）、readonly conf、签发器配置都在，FREEZE-RECORD 的 name 也一致 |

**readonly g32s 与线上 g32r 的差异**（逐文件，包名已归一化）：
- 启动脚本 `cmp` 相同（`560a74d5…`）；监护除 BASE 外相同；python 配置相同。
- conf 只有两行不同：`G2_KNOWN_PIDFILES`（g31h → g32r 的 run.pid）和 `G2_SENDER_CONFIG_SHA256`。
- sender 配置只有 `python_files["g2_reconcile.py"]` 不同（`4d355588` → `a7d5ef90`，即 FIX3）。

**readonly 与 live 的差异**：
- sender 配置只有两项不同：`extension_ledger_path` 从 readonly 改为生产账本，`wallet_lock_path` 从 readonly 锁改为 `probe-wallet.lock`。
- python 配置结构相同。
- conf 只差 `G2_SENDER_READONLY=1` ↔ `G2_SENDER_SUBMIT=1`、配置文件名和 sha、以及 `G2_KNOWN_PIDFILES`。
- 二进制和 python 树逐字节相同。

**readonly 包里有没有 submit 路径**（原始 grep，不依赖我写的 scan 工具）：在 python 树、tools、二进制和数据文件之外的所有文本文件里搜 `sender-submit|G2_SENDER_SUBMIT|run_reconcile|LIVE_AUTH|probe-wallet.lock|生产账本路径|*.live.json`，命中只有三类：
- cutover 里的 5 行负向检查，都标了 `NEG-CHECK`，作用是"若出现 submit 就 ABORT/TERM"；
- 启动脚本第 7 行注释："this script has no code path that passes --sender-submit"；
- `SHA256SUMS` 和 `FROZEN-SOURCE-MANIFEST` 里出现的文件名 `python/run_reconcile.sh`。python 树是冻结候选的一部分，被摘要绑定，两变体相同；readonly 的 cutover 不会去起它，这一点由 scan 闸保证（见 N1c）。

## 3. 负例（全部按预期失败；括号内是退出码和关键输出）

**任务要求的 5 类：**

| id | 场景 | 结果 |
|---|---|---|
| N1a | readonly 启动模板里混入 `--sender-submit` | freeze rc=20 `readonly start script carries a submit flag` |
| N1b | readonly conf 模板混入 `G2_SENDER_SUBMIT=1` | freeze rc=20 `variant scan FAILED` |
| N1c | readonly cutover 里混入启动 `run_reconcile.sh` 的一行 | freeze rc=20 `variant scan FAILED` |
| N1d | 已解包的 readonly 包 conf 被追加 `G2_SENDER_SUBMIT=1` | check rc=2 `FAIL scan[readonly] … config/live-shadow.conf:27:G2_SENDER_SUBMIT`（盒上还会先因 SHA256SUMS 不符而失败） |
| N1e | readonly 包里多了一个 `sender-config.live.json` | check rc=2 `FAIL no live config file in this readonly package` |
| N2 | live 的 `sender/intents/` 非空 | check rc=2 `FAIL runbook (a): intents_dir EMPTY (Rust refuses INTENTS_DIR_NOT_EMPTY)` |
| N3a | live 生产账本为 0644 | check rc=2 `FAIL runbook (c): PRODUCTION extension ledger: regular, 0600 … mode=0o644` |
| N3b | 生产账本不存在（没做 genesis） | check rc=2 `FAIL runbook (c): PRODUCTION extension ledger exists` |
| N4a | 授权文件 sha 不符 | check rc=2 `FAIL LIVE_AUTH_FILE sha256 == LIVE_AUTH_SHA256` |
| N4b | GO 时没给授权文件和 sha | rc=2 `FAIL LIVE_AUTH_FILE + LIVE_AUTH_SHA256 given` |
| N4c | 授权文件不存在 | rc=2 `FAIL LIVE_AUTH_FILE exists` |
| N4d | sha 是大写或非 64 位小写 hex | rc=2 `FAIL LIVE_AUTH_SHA256 is 64 lower-case hex` |
| P4 | 授权文件 sha 正确（对照组） | rc=0 `OK LIVE_AUTH_FILE sha256 == LIVE_AUTH_SHA256` |
| N5a | `--old-kind g31h` 配 g32r 的路径 | freeze rc=64 `does not match the old package path` |
| N5b | live 的旧包类型不是 g32s | freeze rc=64 `only replaces a g32s readonly package` |
| N5c | 把 g32r 包当作 g31h 做 old-check | rc=2 `FAIL g31h conf is plain shadow` |
| N5d | 把 g32r 包当作 g32s 做 old-check | rc=2 `FAIL old package dir name is g32s-<UTC>` |
| N5e | 旧包 bin sha 不符（用了 g31h 的 7d6e6a9d） | rc=2 `FAIL old binary sha == OLD_BIN_SHA` |
| N5f | freeze 时本地旧包副本与 `--old-bin-sha` 不符 | freeze rc=20 `old-check on the local copy … FAILED` |

**扩展负例：**

| id | 场景 | 结果 |
|---|---|---|
| N0 | W3 源码在冻结期间被执行器改动（`g2_live_shadow.rs` 从 `949855…` 变为 `3c3a10…`） | freeze rc=20 `W3 sources != --source-manifest`（真实发生，见 scratchpad `r3sb/NEG0-source-changed-during-sandbox.out`） |
| N6a–c | 账本追加一条合法链上的 `reserve`，即未终结 attempt | check rc=2 `FAIL runbook (b)`；preflight full/ledger 两种模式都 rc=2，`LEDGER_HAS_NON_TERMINAL_ATTEMPT_OR_STOPPED`，`ledger_pending=["sandbox-synthetic-attempt-1"]` |
| N6d–e | 账本追加 `stop` | check rc=2 `FAIL production ledger not stopped`；preflight `ledger_stopped: true` |
| N6f | 账本哈希链被破坏 | check rc=2 `FAIL production ledger hash chain` |
| N7a–b | 终审记录的 `reviewed_candidate_sha256` 不是本候选 | check rc=2；preflight `FINAL_LEVEL1_REVIEW_NOT_ACCEPTED_OR_SOURCE_MISMATCH` |
| N7c | ART 记录在 commit 之后又被改过 | preflight `FILE_REFERENCE_SHA_MISMATCH` |
| N7d | 终审记录不存在 | check rc=2 `FAIL runbook (d): final-level1-record.json exists` |
| N8 | live 的 `--expect-r2-digest` 不符 | freeze rc=20 |
| N9a | live 没给 `--live-monitor` | freeze rc=64 |
| N9b | live 二进制没有 check-sender-config 且没有放行 | freeze rc=20 |
| N9c | auto 模式下源码有该旗标、二进制没有 | freeze rc=20 `source has it=1 but binary has it=0` |
| N10a | 源码清单被篡改一字节 | freeze rc=20 |
| N10b | `--binary-sha` 不符 | freeze rc=20 |
| N11a–b | readonly 账本为 0644，或 sha 变了 | check rc=2 |

每一组负例做完都会恢复现场；最后的基线 B6–B8 重新跑一遍仍为 OK/PASS，两包的 SHA256SUMS 也仍然通过。

## 4. cutover 片段的单元测试（macOS 没有 /proc，所以拿渲染后脚本的原文片段来测）

| id | 测什么 | 结果 |
|---|---|---|
| U1a–c | `lock_holders` 的 awk：按主:次设备号:inode 匹配；在 stat 不支持 `%Hd`/`%Ld` 时退回只按 inode 匹配 | 匹配到 `2059495 777`；无匹配时为空；退回 inode 时会多出 `1452919`（另一个文件系统上同号 inode），注释里写明这种情况属于 fail-safe |
| U2a–i | `--check-sender-config` 的 JSON 核对器（按 Rust 测试里的输出格式造样例） | readonly 的 OK 行通过；以下各情形都被拒：摘要不符、readonly 包拿到 submit=true、FAIL 行、没有 JSON、live 下 `ledger_pending=true`、`ledger_blocked`、`signer_file=verified`（说明读过钥文件） |
| U3a–f | freeze 的 `#@IF` 渲染器 | 未闭合、多余的 ENDIF、嵌套、未知变体都会报错；两变体的正常渲染正确 |
| U4a–e | 渲染后的两份 cutover 和两份启动脚本跑 `bash -n`；渲染结果里没有残留 `#@` | 全部通过 |

## 5. 沙盒中发现并已修复的问题（都在定稿前修好，并且两次全量复跑都通过）
1. **渲染器吞错**：`render_blocks ... || die` 这种写法里 `set -e` 不起作用，awk 因 `#@IF` 不配对而 exit 3/4/5 时，函数仍然返回 0。现在在 awk 之后显式 `|| return $?`（U3a–d 证明已修好）。
2. **`/proc/locks` 只比 inode**：其他文件系统上同号的 inode 可能被误认成持锁者。现在改为比"主:次设备号:inode"（U1）。
3. **scan 在 Mac 上拿本地路径去比 conf 里的盒上路径**：已加 `--box-dir`。
4. **cutover 注释里有 `#@IF` 字样**，被"不得残留标记"的闸当成残留，已改写注释。
5. **`--check-sender-config` 的调用方式按 W3 FIX3 源码对齐**：输出是一行 `sender_config_check` JSON，退出码 0 或 3；clap 仍要求 `--work-dir/--allowed-root/--ledger-dir/--v2-fees/--universe`。现在给这几个参数传 `runs/` 下不会被创建的路径，并在跑完后断言它们确实没被创建；另外显式传 `--executor`。

## 6. 局限与待办
- cutover 的 DRY/GO/ROLLBACK 还没有真实运行过。停与起的顺序、端口闸、PID 复用防护、巡检改指和恢复都需要一级逐行审读，然后由**盒上 DRY**首次实跑（DRY 只读）。GO 和 ROLLBACK 的首次执行就是真实换装。
- live preflight 的正路径用的是合成终审记录，那个 ART 仓库也是 scratch 仓库。真记录在盒上的形状（包括 `art_repository_path` 是否真的在盒上）只有到盒上 DRY 才能验证。
- 窗口检查依赖当前时间；沙盒运行时是 2026-10-18T19:4xZ，落在窗口内。窗口在 **2026-10-21T19:38:20Z** 结束，届时 S2 的 DRY 必然 FAIL，因为 b2 的 `BATCH_STOP_UTC` 就是这个时刻。
- 源码清单只是沙盒快照（`da97eb0c…`，160 个文件）。W3 仍在变，正式清单必须等 FIX3 定稿后由一级重新生成。
- BLOCKER-1 以及 README §4 的其余各项，需一级裁定。

## 7. staging-r3 全部文件 sha256（2026-10-19T04:54:10Z，共 360 个；在 staging-r3 目录内 `shasum -a 256 -c` 自核，并用 `find . -type f` 核对没有遗漏）
路径均相对于 `staging-r3/`。分三组：(A) 本执行器的交付物；(B) 从 staging-r2 复制的 `inherit-g31h/`；(C) **不是本执行器写的**——构建子代理放的 `frozen*/`，一级做的源码清单、`logs/` 和 `out/` 下的冻结产物（含最终 readonly 包 `g32s-20261018T225742Z` 及 SUPERSEDED 说明）。C 组仅为留档，我从未改动（与 23:28:02Z 版逐行相同）。独审 #6 改动见 §12.6，首次实盘 as-is 改动见 §13.5。

**(A) 本执行器交付物（23 个）**
```
511df3f496c8119ae243bc6139933168ed445ccac96913fff7a556944a8ccea6  README-CUTOVER-R3.md
5108abc3f1d416e3c6aaf3a5305d050f606ac59eae8b0056fb08648b5661c8ac  code-registry.json
87fe5579a450d9b7ce1c607e2db89909b06980722038cd2ecc63460e6a2ecbdc  cutover.sh
ea96bc10dd7b542cc0f325b9381a094c3f75756044df3a7d24e18ae24cef6af7  deploy-params.json
572086d6cc80a7acf4fd2c0afb81d877a773a732d5f9433688376272060ab615  freeze.sh
f18cd3a6201a2a42cf303f10d031b30c96c550ef75f0b079a7b0b2d24e9bec61  pkg-template/bin/start-live-shadow.live.sh
560a74d57a3ea07e526cb44ddf311f55c42ab5d1bbbc15ac1deb8e8faf47be62  pkg-template/bin/start-live-shadow.readonly.sh
f0c0518758558705cde2904c20def01be31b95dd97db0e307e5ed5e4dee052b9  pkg-template/config/g2-python.template.json
ec0698b48ad2dfb927781355cfda7217c2d2f212d3562684a8df0605d8cb80b6  pkg-template/config/live-shadow.conf
7697ddc7a545e8cfbeacf7119fe805031610f8cbafb78a2562af2c05ea72112c  pkg-template/config/sender-config.template.json
01eb2e06e6f63bf59f737e1b71f66fe34a8bfc35cd851c6bda21447cf65b880e  pkg-template/materials/monitor_first10_r2.py
20a0570bb83c71cd01602f9debb266436e82a1e273da9a2deca5c964bc6a332a  pkg-template/materials/monitor_live_r3.py
42ff3fcc256c688a28e2895349cd7e75a31198082ed0ef9bf2be1200e2765d4c  sandbox/run-sandbox.sh
94fca332aa0aa28c0315602ebacf3986f32ad6b6af64c675c28cbfa1a24065c7  tests/test_final_record.py
8849ab92d5cdcde1bb2a99921d196855477aef017d79e03f43ac7501d7020788  tests/test_monitor_live_r3.py
7ff6401191f35d42d2395d8f02aa66a3316d87fa2d2449c5bb627c373bcdaff4  tests/test_regen_evidence.py
ea1b94dce7407b31cf67c6dbe1369488244282a75285ab5c7dad6a86c0f8bdec  tests/test_submit_probe.py
00ddaa903be28a64962041939bd36b52dd3e2cbb5f81855b309aafecd69140de  tools/g32_configs.py
623c69cd3e399dc065d3d60af417dd71192179d36638fc33d04713072a4f9cf3  tools/g32_depfile.py
c964ae1a5b97171883a73a6a5bcaf145732dca450143630e6de451284c288f29  tools/g32_final_record.py
d71f732ba15f8ad62c2b1c86ea019c64e6a35e4a026fc313804a099e6a75f1b6  tools/g32_live_preflight.py
fb7310461dd26474943f1e80cbe441e3632cdd60ac8d37a3eee3e2701db78c25  tools/g32_regen_evidence.py
ab41c2d3dbbd9a0a6a64e44e0e0f17e20ff6061353973f9e29f8fa5e0ac76796  tools/g32_submit_probe.py
```
**(B) inherit-g31h（15 个）**
```
601ce4899febb3e653eb04f322da52cadd555242b8a959b5be9ee0b1b39314fc  inherit-g31h/G31H-SHA256SUMS.orig
0281886768b7a059cbcd3d568d33ad89384831672a19ded782a17a37c0d9a88e  inherit-g31h/INHERIT-SHA256SUMS
9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a  inherit-g31h/config/evidence.jsonl
a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832  inherit-g31h/config/layouts.json
c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff  inherit-g31h/config/observation_allowlist.json
8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e  inherit-g31h/config/universe.json
5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65  inherit-g31h/config/v2_fee_table.toml
a0cc87692f74e4a56974db6b2c30b76de507101a94b178bdc9dcbd5ff034fc93  inherit-g31h/materials/T570-EVIDENCE-MANIFEST.sha256
947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd  inherit-g31h/materials/T570-PACKAGE-SHA256SUMS
019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306  inherit-g31h/materials/T570-SOURCE-MANIFEST.sha256
de46a5bda8a708fa43deda530b6d30c047dce2dd674906a5a4c724a7f874cacf  inherit-g31h/materials/T590-ROOT-INTAKE.json
507e7273582114989089c77a6eb5492fcef67ed53e291db4a6bbcf65cbe8b7db  inherit-g31h/materials/T590-review.json
efae150efcdebc25e0cbe4755fc5120b897bba64574f85a0fa8be328929c9056  inherit-g31h/materials/old-pid-identity-check.py
936bb02ad766495049138551c685c5efbf11aac03baa22ab3f6750ec558ff632  inherit-g31h/materials/post-stop-zero-check.py
da21fbc0c1da9bd6863a011919d7d973611d236f8cf45b3045e521e82717bb86  inherit-g31h/materials/preflight.py
```
**(C) 非本执行器写入（322 个）**
```
77119d67fc46914357422604f42b7ca76d520ead51adb01dc7944278358918b8  FIX3-SOURCE-MANIFEST-r3b.sha256
54e7941f9b698bf173c6fb3399c46c556fa09a968af1281f1987a5f6d0cff5fd  FIX3-SOURCE-MANIFEST.sha256
7b57b2b04851ea8cd9e2b8ad00da990e7429cc0d15c77c179a8fb0fac702ab30  R38-SOURCE-MANIFEST.sha256
72cc026a79ad0573af14b498a7b639a6757077b357870eeb4ae8c1705985197d  R39-SOURCE-MANIFEST.sha256
db9e78c6347d78597f1388e8bf9292b7e33abc03c8b1c51066b912ad137338fc  frozen-r3-8/SUPERSEDED.txt
f735f8908c3d4710e4e26ca2bf66cb29060c3a9eddf494b0b2f5cb38167a1b67  frozen-r3-8/g2-live-shadow
0f3eeccfa43c77e5b9100197bb1eba5d9a7a909887b660c62c5d7f8a68cdd975  frozen-r3-8/g2-live-shadow.sha256
d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4  frozen-r3-9/g2-live-shadow
5d5d36461c6d03da1909f8abd5206869d88da17e0cbebfb0580867845908a130  frozen-r3-9/g2-live-shadow.sha256
50bd12d11af0fb30d54b27958aba86f1e2c1f9a59ae4f983a46ab8e002c6a3cf  frozen/SUPERSEDED.txt
5e7d57152d6acf0265077a749ef7f69f84a97fdd466a1c5b7fc59ead95c46973  frozen/g2-live-shadow
b44f48c1b4514a6aaa10b23d56b2fb9795d4445b0a8f88199471c27dcc4b8a79  frozen/g2-live-shadow.sha256
baf74273549ba00f5a0bfef6a6c13d412af2a3b7326254e3b754f5fce853ab62  logs/freeze-g32s-20261018T201832Z.log
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  logs/freeze-g32s-20261018T201832Z.src-diff
008688c8698af3ede8c1f9bd86c9eaf8d82d45049a6d8fcf38516d1071b58c03  logs/freeze-g32s-20261018T210213Z.log
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  logs/freeze-g32s-20261018T210213Z.src-diff
bc0caf9635a6ab5598b5d13dc3a0e72b089016b2edfaba3232d8b92ec475ac60  logs/freeze-g32s-20261018T222029Z.log
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  logs/freeze-g32s-20261018T222029Z.src-diff
5f609b6cb84ede01465c7eb4ee3b1f43ebfac21baa32b46e1854c6906d61e73d  logs/freeze-g32s-20261018T225742Z.log
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  logs/freeze-g32s-20261018T225742Z.src-diff
0ace3e6121bee60bca2eebd9d2ae0b85a13fb9d8f660b934c0eb9e73b4404c21  out/SUPERSEDED-g32s-201832Z-210213Z.txt
6ec1acdd60bab3532ff797e6b6c6318bd6b29569b1b4c539b9a61f517d6c88f0  out/SUPERSEDED-g32s-222029Z.txt
cdd12d60dc7a0f3f18dd50d313a91e51a4adedfe4a564e68f7bf6f720cf30e65  out/g32s-20261018T201832Z.tar
c5e2af8e1e34e67fe860cb0673e712768016153f43b5c3b34ef7ff8b6df7f331  out/g32s-20261018T201832Z.tar.sha256
9aa0b4baae337387c236cc81a0f6e7917881244ac4ec380d2d94a9744ca71922  out/g32s-20261018T201832Z/SHA256SUMS
5e7d57152d6acf0265077a749ef7f69f84a97fdd466a1c5b7fc59ead95c46973  out/g32s-20261018T201832Z/bin/g2-live-shadow
560a74d57a3ea07e526cb44ddf311f55c42ab5d1bbbc15ac1deb8e8faf47be62  out/g32s-20261018T201832Z/bin/start-live-shadow.sh
5108abc3f1d416e3c6aaf3a5305d050f606ac59eae8b0056fb08648b5661c8ac  out/g32s-20261018T201832Z/config/code-registry.json
c395744692a65af09545f6873bc41f794d4d9e90f192a2c3de31c187abf4221d  out/g32s-20261018T201832Z/config/deploy-params.json
9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a  out/g32s-20261018T201832Z/config/evidence.jsonl
26b8a9791c33bb829d0cb58f8d95da6006c8695f3e44766cd1748004dea51ead  out/g32s-20261018T201832Z/config/g2-python.readonly.json
a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832  out/g32s-20261018T201832Z/config/layouts.json
86825014126fc09d8c111a55bb8b18f46291ff9f84318a94e66872e6b31d4da7  out/g32s-20261018T201832Z/config/live-shadow.conf
c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff  out/g32s-20261018T201832Z/config/observation_allowlist.json
e70478665cbae0baa3a95153805f7791f0a5420cd80956302312aa3266155338  out/g32s-20261018T201832Z/config/sender-config.readonly.json
8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e  out/g32s-20261018T201832Z/config/universe.json
5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65  out/g32s-20261018T201832Z/config/v2_fee_table.toml
2fe5870fdda1f16266400cf34e203a4d7e876d6154e57246eeeed5c9feed8558  out/g32s-20261018T201832Z/materials/FREEZE-RECORD.json
54e7941f9b698bf173c6fb3399c46c556fa09a968af1281f1987a5f6d0cff5fd  out/g32s-20261018T201832Z/materials/FROZEN-SOURCE-MANIFEST.sha256
a0cc87692f74e4a56974db6b2c30b76de507101a94b178bdc9dcbd5ff034fc93  out/g32s-20261018T201832Z/materials/T570-EVIDENCE-MANIFEST.sha256
947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd  out/g32s-20261018T201832Z/materials/T570-PACKAGE-SHA256SUMS
019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306  out/g32s-20261018T201832Z/materials/T570-SOURCE-MANIFEST.sha256
de46a5bda8a708fa43deda530b6d30c047dce2dd674906a5a4c724a7f874cacf  out/g32s-20261018T201832Z/materials/T590-ROOT-INTAKE.json
507e7273582114989089c77a6eb5492fcef67ed53e291db4a6bbcf65cbe8b7db  out/g32s-20261018T201832Z/materials/T590-review.json
357f05844389d8ae278eb698ff74f3512af234c9bd350dc339826d81884990ec  out/g32s-20261018T201832Z/materials/g2_sender.rs.frozen
8de63bc269bb444f6a55e4035345eddc95eacf86ee6fcf4f72b042ed9232f211  out/g32s-20261018T201832Z/materials/monitor_first10_r2.py
efae150efcdebc25e0cbe4755fc5120b897bba64574f85a0fa8be328929c9056  out/g32s-20261018T201832Z/materials/old-pid-identity-check.py
936bb02ad766495049138551c685c5efbf11aac03baa22ab3f6750ec558ff632  out/g32s-20261018T201832Z/materials/post-stop-zero-check.py
da21fbc0c1da9bd6863a011919d7d973611d236f8cf45b3045e521e82717bb86  out/g32s-20261018T201832Z/materials/preflight.py
dc799eb6cce0283845b854e1b8d8842c71058076526cded0528e08b643a954fb  out/g32s-20261018T201832Z/materials/python-manifest.json
72f100ddccdf906ca1a50e331105bc00af891b766f72e5baed3a412071284fcd  out/g32s-20261018T201832Z/python/B2-COPY-MANIFEST.sha256
8d58ec817502833bcdf1a6121792c0f090824f97d45215c6d08d1b7fe62d6625  out/g32s-20261018T201832Z/python/b2/arb_candidate.py
c2f34daf5eb8a572d12244e4abdb6fb5c42eedf90451d4d81796c2a4a8fb8877  out/g32s-20261018T201832Z/python/b2/arb_runtime_adapter.py
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T201832Z/python/b2/base/create_entrypoint-audited-reference.py
9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd  out/g32s-20261018T201832Z/python/b2/base/early_smoke.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T201832Z/python/b2/base/head_gate.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T201832Z/python/b2/base/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T201832Z/python/b2/base/r2_sender.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T201832Z/python/b2/base/runtime.bin
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T201832Z/python/b2/create_entrypoint.py
d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9  out/g32s-20261018T201832Z/python/b2/frozen_bridge.py
dbe0452de71e0df3e2f1a8a4a460bd9752cbc721ddc8ecc64e1f7805aad02b7c  out/g32s-20261018T201832Z/python/b2/frozen_bridge_binding.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T201832Z/python/b2/head_gate.py
789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d  out/g32s-20261018T201832Z/python/b2/initcode.bin
8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8  out/g32s-20261018T201832Z/python/b2/native_ledger_rebuild.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T201832Z/python/b2/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T201832Z/python/b2/r2_sender.py
580f472bd4cd9ed717745330fbb341ef2036e22b601c4d707491b3342760f48e  out/g32s-20261018T201832Z/python/b2/r7_batch.py
fff24bc987e7228def8cbd36c18d9266b35ea83f699152980183e5995fa48c5b  out/g32s-20261018T201832Z/python/b2/record_inputs.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T201832Z/python/b2/runtime.bin
dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e  out/g32s-20261018T201832Z/python/b2/sender_primitive.py
34da2a6ebfbadf08f8e503e780f3070a285e28015f1a70e1aaae45db30596472  out/g32s-20261018T201832Z/python/b2/sim_assert.py
bb022dfac7bb902b5735e75bdb6e452eeebbc75f10871851062e33339e87f893  out/g32s-20261018T201832Z/python/b2/tests/offline_cli_entry.py
0dce17984272d105a71b4977b9e67faa382f8751ceff92c173e2150548af6961  out/g32s-20261018T201832Z/python/b2/tests/synthetic_scope_support.py
9853cc9d3215b3091cb1da107b4ef76ecb8807ce4f1fc63de8ca11c996836c6a  out/g32s-20261018T201832Z/python/b2/tests/test_bridge_integration.py
34e5385b8afdb767363f317292cd52a1a90ab33df52aa2fde4af0f6c8d663595  out/g32s-20261018T201832Z/python/b2/tests/test_runtime_bridge_adapter.py
de616acfacdc85fd5f4e7be32ef27df5c5f852b6d3f2d85fd62958854b966538  out/g32s-20261018T201832Z/python/b2/tests/test_sim_assert.py
3eca10211e8f8ad109068488a7b36abe2dabe07d9b138ea0b341e7800619ab7d  out/g32s-20261018T201832Z/python/b2/tests/test_t1n_follow_continue.py
07f6494a730c4a18c090fed7dd121ace0497d78ce417fae7bb20b7890a3fce88  out/g32s-20261018T201832Z/python/b2/tests/test_t500_native_rebase.py
2984ee9064bd7cabe30ece19f7cf422deccdf32b84293553464a3fe0699f17f8  out/g32s-20261018T201832Z/python/b2/tests/test_t506_r4_policy_and_tightening.py
7ab01ee27ff960349363d3aeb5b51818dab5c9f46156a4ba52aa2566744522c8  out/g32s-20261018T201832Z/python/b2/tests/test_t518_native_loader_authority.py
a13632aa784d889d518f29e8a7e85d1cf3f0a1f537e8ea528269d6686f3a271f  out/g32s-20261018T201832Z/python/b2/tests/test_t538_nonce_authority.py
8d7a250dde722b3c78f87c366ea5414c53ac5174390155727f8ce7a8dd03d097  out/g32s-20261018T201832Z/python/b2/tests/test_t545_two_attempt_serial_sender.py
daa844b7cf46471fad3b198ac797ad8907da5fd467808244ba672e6f7959cfd4  out/g32s-20261018T201832Z/python/b2/tests/test_t566_counterexamples.py
049df101e7781f12f659926d9ce3712f7542eb1fdb1788d72d719b611b6f7d4e  out/g32s-20261018T201832Z/python/b2/tests/test_t566_r7_contract.py
9743eeb34e0655d10ea7b74cac6dc9d1b946b10a447a21a4f0b9c24d6d710ea6  out/g32s-20261018T201832Z/python/b2/tests/test_t579_complete_cli.py
fe8e8307ca2ff9d21843c5a7bffdb1a96788e61455ee267705bfd1b7aec3f6b4  out/g32s-20261018T201832Z/python/b2/tests/test_t595_scope_removed.py
f6d701e66fd1544e560445c8e81c5b9f6b071cafaa59b525763530964e9a38ca  out/g32s-20261018T201832Z/python/extension_genesis.py
04bc01176b6b04988398ffe4e936f23298a58afd61757788f7adb8fc43eade28  out/g32s-20261018T201832Z/python/g2_common.py
055a82f2faf1c75a120729df0505266619cee25657c83167e6e7377f04253ecd  out/g32s-20261018T201832Z/python/g2_lease_issuer.py
a7d5ef90ca49ebbc1f7055b8d7a3e41415596d1d3f2ceb583c522fda7bba2481  out/g32s-20261018T201832Z/python/g2_reconcile.py
b4d9e0e733187293dd4d542b10bab7c9c2a510f19327337278b067111d315334  out/g32s-20261018T201832Z/python/make_code_registry.py
1a549dfa010efce8248cc041b398c41715b8f1b7e4e17fbe71181e8036e24cd7  out/g32s-20261018T201832Z/python/r2_digest.py
ee718983be2df8a08df516df72697ebcb817cd77a61a97edd28aded3c6dcc228  out/g32s-20261018T201832Z/python/run_issuer.sh
8aa4e123a171184c23f317358f4d206edbb39ec7d33520567731a55d4eb565aa  out/g32s-20261018T201832Z/python/run_reconcile.sh
b851536048b452e6651431fcdb6a07ac3a9f3960d36338860807f8de9fc331aa  out/g32s-20261018T201832Z/t1p-cutover-g32s.sh
5729164b696099810d9d614cce16cfe95bfebbb58da5cd6b18c5a62f45d35253  out/g32s-20261018T201832Z/tools/g32_configs.py
fe509994658b51fd4e8d90ade19a6179a0a7fac3897db81c79d690881191ddb3  out/g32s-20261018T210213Z.tar
bc8a6e29d6615b9c632cb4a5f4ec8c33961e7693f8140c5e1cf94c52177e69c8  out/g32s-20261018T210213Z.tar.sha256
6015f5e06e4f0cdd3143dcd38c7b16cd312e9ea5776f50b3a26cd503aa1eb3ce  out/g32s-20261018T210213Z/SHA256SUMS
5e7d57152d6acf0265077a749ef7f69f84a97fdd466a1c5b7fc59ead95c46973  out/g32s-20261018T210213Z/bin/g2-live-shadow
560a74d57a3ea07e526cb44ddf311f55c42ab5d1bbbc15ac1deb8e8faf47be62  out/g32s-20261018T210213Z/bin/start-live-shadow.sh
5108abc3f1d416e3c6aaf3a5305d050f606ac59eae8b0056fb08648b5661c8ac  out/g32s-20261018T210213Z/config/code-registry.json
c395744692a65af09545f6873bc41f794d4d9e90f192a2c3de31c187abf4221d  out/g32s-20261018T210213Z/config/deploy-params.json
9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a  out/g32s-20261018T210213Z/config/evidence.jsonl
842acf8cf2f81648c5ccc7c9a7b684d49d5688d0d97fc1cb281a20363daacd63  out/g32s-20261018T210213Z/config/g2-python.readonly.json
a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832  out/g32s-20261018T210213Z/config/layouts.json
78459011a3d71e3030902d44b5be8c38f69bed4b57104937775c3d11a86545f1  out/g32s-20261018T210213Z/config/live-shadow.conf
c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff  out/g32s-20261018T210213Z/config/observation_allowlist.json
a5ab07968dd8cacbf8451a743d807be125d39d92321626051af9a0b577d84dcc  out/g32s-20261018T210213Z/config/sender-config.readonly.json
8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e  out/g32s-20261018T210213Z/config/universe.json
5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65  out/g32s-20261018T210213Z/config/v2_fee_table.toml
6fb429f894a4c7c3054154c15ea2c97e9fe8d4c0753daa57733f22cddd9b7397  out/g32s-20261018T210213Z/materials/FREEZE-RECORD.json
77119d67fc46914357422604f42b7ca76d520ead51adb01dc7944278358918b8  out/g32s-20261018T210213Z/materials/FROZEN-SOURCE-MANIFEST.sha256
a0cc87692f74e4a56974db6b2c30b76de507101a94b178bdc9dcbd5ff034fc93  out/g32s-20261018T210213Z/materials/T570-EVIDENCE-MANIFEST.sha256
947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd  out/g32s-20261018T210213Z/materials/T570-PACKAGE-SHA256SUMS
019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306  out/g32s-20261018T210213Z/materials/T570-SOURCE-MANIFEST.sha256
de46a5bda8a708fa43deda530b6d30c047dce2dd674906a5a4c724a7f874cacf  out/g32s-20261018T210213Z/materials/T590-ROOT-INTAKE.json
507e7273582114989089c77a6eb5492fcef67ed53e291db4a6bbcf65cbe8b7db  out/g32s-20261018T210213Z/materials/T590-review.json
357f05844389d8ae278eb698ff74f3512af234c9bd350dc339826d81884990ec  out/g32s-20261018T210213Z/materials/g2_sender.rs.frozen
96f9358de3746d6e5e731c232b399210257e173001c1c42d0cceabe806d55f9a  out/g32s-20261018T210213Z/materials/monitor_first10_r2.py
efae150efcdebc25e0cbe4755fc5120b897bba64574f85a0fa8be328929c9056  out/g32s-20261018T210213Z/materials/old-pid-identity-check.py
936bb02ad766495049138551c685c5efbf11aac03baa22ab3f6750ec558ff632  out/g32s-20261018T210213Z/materials/post-stop-zero-check.py
da21fbc0c1da9bd6863a011919d7d973611d236f8cf45b3045e521e82717bb86  out/g32s-20261018T210213Z/materials/preflight.py
5b3437b17b74dd0c153e8bbcbcce179441cb29fa6d5f7bd7ad44250e417b8e20  out/g32s-20261018T210213Z/materials/python-manifest.json
72f100ddccdf906ca1a50e331105bc00af891b766f72e5baed3a412071284fcd  out/g32s-20261018T210213Z/python/B2-COPY-MANIFEST.sha256
8d58ec817502833bcdf1a6121792c0f090824f97d45215c6d08d1b7fe62d6625  out/g32s-20261018T210213Z/python/b2/arb_candidate.py
c2f34daf5eb8a572d12244e4abdb6fb5c42eedf90451d4d81796c2a4a8fb8877  out/g32s-20261018T210213Z/python/b2/arb_runtime_adapter.py
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T210213Z/python/b2/base/create_entrypoint-audited-reference.py
9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd  out/g32s-20261018T210213Z/python/b2/base/early_smoke.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T210213Z/python/b2/base/head_gate.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T210213Z/python/b2/base/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T210213Z/python/b2/base/r2_sender.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T210213Z/python/b2/base/runtime.bin
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T210213Z/python/b2/create_entrypoint.py
d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9  out/g32s-20261018T210213Z/python/b2/frozen_bridge.py
dbe0452de71e0df3e2f1a8a4a460bd9752cbc721ddc8ecc64e1f7805aad02b7c  out/g32s-20261018T210213Z/python/b2/frozen_bridge_binding.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T210213Z/python/b2/head_gate.py
789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d  out/g32s-20261018T210213Z/python/b2/initcode.bin
8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8  out/g32s-20261018T210213Z/python/b2/native_ledger_rebuild.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T210213Z/python/b2/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T210213Z/python/b2/r2_sender.py
580f472bd4cd9ed717745330fbb341ef2036e22b601c4d707491b3342760f48e  out/g32s-20261018T210213Z/python/b2/r7_batch.py
fff24bc987e7228def8cbd36c18d9266b35ea83f699152980183e5995fa48c5b  out/g32s-20261018T210213Z/python/b2/record_inputs.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T210213Z/python/b2/runtime.bin
dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e  out/g32s-20261018T210213Z/python/b2/sender_primitive.py
34da2a6ebfbadf08f8e503e780f3070a285e28015f1a70e1aaae45db30596472  out/g32s-20261018T210213Z/python/b2/sim_assert.py
bb022dfac7bb902b5735e75bdb6e452eeebbc75f10871851062e33339e87f893  out/g32s-20261018T210213Z/python/b2/tests/offline_cli_entry.py
0dce17984272d105a71b4977b9e67faa382f8751ceff92c173e2150548af6961  out/g32s-20261018T210213Z/python/b2/tests/synthetic_scope_support.py
9853cc9d3215b3091cb1da107b4ef76ecb8807ce4f1fc63de8ca11c996836c6a  out/g32s-20261018T210213Z/python/b2/tests/test_bridge_integration.py
34e5385b8afdb767363f317292cd52a1a90ab33df52aa2fde4af0f6c8d663595  out/g32s-20261018T210213Z/python/b2/tests/test_runtime_bridge_adapter.py
de616acfacdc85fd5f4e7be32ef27df5c5f852b6d3f2d85fd62958854b966538  out/g32s-20261018T210213Z/python/b2/tests/test_sim_assert.py
3eca10211e8f8ad109068488a7b36abe2dabe07d9b138ea0b341e7800619ab7d  out/g32s-20261018T210213Z/python/b2/tests/test_t1n_follow_continue.py
07f6494a730c4a18c090fed7dd121ace0497d78ce417fae7bb20b7890a3fce88  out/g32s-20261018T210213Z/python/b2/tests/test_t500_native_rebase.py
2984ee9064bd7cabe30ece19f7cf422deccdf32b84293553464a3fe0699f17f8  out/g32s-20261018T210213Z/python/b2/tests/test_t506_r4_policy_and_tightening.py
7ab01ee27ff960349363d3aeb5b51818dab5c9f46156a4ba52aa2566744522c8  out/g32s-20261018T210213Z/python/b2/tests/test_t518_native_loader_authority.py
a13632aa784d889d518f29e8a7e85d1cf3f0a1f537e8ea528269d6686f3a271f  out/g32s-20261018T210213Z/python/b2/tests/test_t538_nonce_authority.py
8d7a250dde722b3c78f87c366ea5414c53ac5174390155727f8ce7a8dd03d097  out/g32s-20261018T210213Z/python/b2/tests/test_t545_two_attempt_serial_sender.py
daa844b7cf46471fad3b198ac797ad8907da5fd467808244ba672e6f7959cfd4  out/g32s-20261018T210213Z/python/b2/tests/test_t566_counterexamples.py
049df101e7781f12f659926d9ce3712f7542eb1fdb1788d72d719b611b6f7d4e  out/g32s-20261018T210213Z/python/b2/tests/test_t566_r7_contract.py
9743eeb34e0655d10ea7b74cac6dc9d1b946b10a447a21a4f0b9c24d6d710ea6  out/g32s-20261018T210213Z/python/b2/tests/test_t579_complete_cli.py
fe8e8307ca2ff9d21843c5a7bffdb1a96788e61455ee267705bfd1b7aec3f6b4  out/g32s-20261018T210213Z/python/b2/tests/test_t595_scope_removed.py
f6d701e66fd1544e560445c8e81c5b9f6b071cafaa59b525763530964e9a38ca  out/g32s-20261018T210213Z/python/extension_genesis.py
04bc01176b6b04988398ffe4e936f23298a58afd61757788f7adb8fc43eade28  out/g32s-20261018T210213Z/python/g2_common.py
055a82f2faf1c75a120729df0505266619cee25657c83167e6e7377f04253ecd  out/g32s-20261018T210213Z/python/g2_lease_issuer.py
a7d5ef90ca49ebbc1f7055b8d7a3e41415596d1d3f2ceb583c522fda7bba2481  out/g32s-20261018T210213Z/python/g2_reconcile.py
b4d9e0e733187293dd4d542b10bab7c9c2a510f19327337278b067111d315334  out/g32s-20261018T210213Z/python/make_code_registry.py
1a549dfa010efce8248cc041b398c41715b8f1b7e4e17fbe71181e8036e24cd7  out/g32s-20261018T210213Z/python/r2_digest.py
ee718983be2df8a08df516df72697ebcb817cd77a61a97edd28aded3c6dcc228  out/g32s-20261018T210213Z/python/run_issuer.sh
8aa4e123a171184c23f317358f4d206edbb39ec7d33520567731a55d4eb565aa  out/g32s-20261018T210213Z/python/run_reconcile.sh
57c9d38a95f37e6498cc5d9aeec9c54b3185a1c384bec96972965aab17d95974  out/g32s-20261018T210213Z/t1p-cutover-g32s.sh
39a3b639c3e6f8af1f4c8d004207918bf43f8c610cd59f9dbaa6adfec148c54d  out/g32s-20261018T210213Z/tools/g32_configs.py
163ac6db2486d78b3697aa478954f75edb1e59b2977128db477a2f6406064e10  out/g32s-20261018T222029Z.tar
d4c866d2d2318a8c52d77a8cf483e06b2e407965c791634201a1dd242c77a776  out/g32s-20261018T222029Z.tar.sha256
1e1f33839df833cfaff7c5b43a0616f0b9b7c7cce0d339a7e6b9a766d2646b37  out/g32s-20261018T222029Z/SHA256SUMS
f735f8908c3d4710e4e26ca2bf66cb29060c3a9eddf494b0b2f5cb38167a1b67  out/g32s-20261018T222029Z/bin/g2-live-shadow
560a74d57a3ea07e526cb44ddf311f55c42ab5d1bbbc15ac1deb8e8faf47be62  out/g32s-20261018T222029Z/bin/start-live-shadow.sh
5108abc3f1d416e3c6aaf3a5305d050f606ac59eae8b0056fb08648b5661c8ac  out/g32s-20261018T222029Z/config/code-registry.json
c395744692a65af09545f6873bc41f794d4d9e90f192a2c3de31c187abf4221d  out/g32s-20261018T222029Z/config/deploy-params.json
9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a  out/g32s-20261018T222029Z/config/evidence.jsonl
4db3772ff5f80af8dad5b8ac3831baa63ab555d97977746d40db982d7b247393  out/g32s-20261018T222029Z/config/g2-python.readonly.json
a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832  out/g32s-20261018T222029Z/config/layouts.json
e1d16968488599cdafe59a77a1a28e5990090aedf498a986f21647b832b98cea  out/g32s-20261018T222029Z/config/live-shadow.conf
c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff  out/g32s-20261018T222029Z/config/observation_allowlist.json
4bf09f5709289dedfd3a1a770945b0223deec46e3d81671f4ae21257708af587  out/g32s-20261018T222029Z/config/sender-config.readonly.json
8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e  out/g32s-20261018T222029Z/config/universe.json
5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65  out/g32s-20261018T222029Z/config/v2_fee_table.toml
293ba3758999c890474a51e636e0d0e0a7fd34aae1e87aeb79ced011acbb10aa  out/g32s-20261018T222029Z/materials/FREEZE-RECORD.json
7b57b2b04851ea8cd9e2b8ad00da990e7429cc0d15c77c179a8fb0fac702ab30  out/g32s-20261018T222029Z/materials/FROZEN-SOURCE-MANIFEST.sha256
a0cc87692f74e4a56974db6b2c30b76de507101a94b178bdc9dcbd5ff034fc93  out/g32s-20261018T222029Z/materials/T570-EVIDENCE-MANIFEST.sha256
947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd  out/g32s-20261018T222029Z/materials/T570-PACKAGE-SHA256SUMS
019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306  out/g32s-20261018T222029Z/materials/T570-SOURCE-MANIFEST.sha256
de46a5bda8a708fa43deda530b6d30c047dce2dd674906a5a4c724a7f874cacf  out/g32s-20261018T222029Z/materials/T590-ROOT-INTAKE.json
507e7273582114989089c77a6eb5492fcef67ed53e291db4a6bbcf65cbe8b7db  out/g32s-20261018T222029Z/materials/T590-review.json
21f25e8eba74f1745368a6a81190b52443fa082e387892dd7689541e2e3f799c  out/g32s-20261018T222029Z/materials/g2_sender.rs.frozen
fe641d1cc5b449ab09ed5592570f95aeee51d9d241aef3c0f690b53cff435df3  out/g32s-20261018T222029Z/materials/monitor_first10_r2.py
efae150efcdebc25e0cbe4755fc5120b897bba64574f85a0fa8be328929c9056  out/g32s-20261018T222029Z/materials/old-pid-identity-check.py
936bb02ad766495049138551c685c5efbf11aac03baa22ab3f6750ec558ff632  out/g32s-20261018T222029Z/materials/post-stop-zero-check.py
da21fbc0c1da9bd6863a011919d7d973611d236f8cf45b3045e521e82717bb86  out/g32s-20261018T222029Z/materials/preflight.py
f1977eff33418a75dac04b1fdd1305ad8d98817c8c468e9b2aeaa1c6fe5c42cf  out/g32s-20261018T222029Z/materials/python-manifest.json
72f100ddccdf906ca1a50e331105bc00af891b766f72e5baed3a412071284fcd  out/g32s-20261018T222029Z/python/B2-COPY-MANIFEST.sha256
8d58ec817502833bcdf1a6121792c0f090824f97d45215c6d08d1b7fe62d6625  out/g32s-20261018T222029Z/python/b2/arb_candidate.py
c2f34daf5eb8a572d12244e4abdb6fb5c42eedf90451d4d81796c2a4a8fb8877  out/g32s-20261018T222029Z/python/b2/arb_runtime_adapter.py
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T222029Z/python/b2/base/create_entrypoint-audited-reference.py
9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd  out/g32s-20261018T222029Z/python/b2/base/early_smoke.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T222029Z/python/b2/base/head_gate.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T222029Z/python/b2/base/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T222029Z/python/b2/base/r2_sender.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T222029Z/python/b2/base/runtime.bin
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T222029Z/python/b2/create_entrypoint.py
d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9  out/g32s-20261018T222029Z/python/b2/frozen_bridge.py
dbe0452de71e0df3e2f1a8a4a460bd9752cbc721ddc8ecc64e1f7805aad02b7c  out/g32s-20261018T222029Z/python/b2/frozen_bridge_binding.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T222029Z/python/b2/head_gate.py
789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d  out/g32s-20261018T222029Z/python/b2/initcode.bin
8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8  out/g32s-20261018T222029Z/python/b2/native_ledger_rebuild.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T222029Z/python/b2/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T222029Z/python/b2/r2_sender.py
580f472bd4cd9ed717745330fbb341ef2036e22b601c4d707491b3342760f48e  out/g32s-20261018T222029Z/python/b2/r7_batch.py
fff24bc987e7228def8cbd36c18d9266b35ea83f699152980183e5995fa48c5b  out/g32s-20261018T222029Z/python/b2/record_inputs.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T222029Z/python/b2/runtime.bin
dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e  out/g32s-20261018T222029Z/python/b2/sender_primitive.py
34da2a6ebfbadf08f8e503e780f3070a285e28015f1a70e1aaae45db30596472  out/g32s-20261018T222029Z/python/b2/sim_assert.py
bb022dfac7bb902b5735e75bdb6e452eeebbc75f10871851062e33339e87f893  out/g32s-20261018T222029Z/python/b2/tests/offline_cli_entry.py
0dce17984272d105a71b4977b9e67faa382f8751ceff92c173e2150548af6961  out/g32s-20261018T222029Z/python/b2/tests/synthetic_scope_support.py
9853cc9d3215b3091cb1da107b4ef76ecb8807ce4f1fc63de8ca11c996836c6a  out/g32s-20261018T222029Z/python/b2/tests/test_bridge_integration.py
34e5385b8afdb767363f317292cd52a1a90ab33df52aa2fde4af0f6c8d663595  out/g32s-20261018T222029Z/python/b2/tests/test_runtime_bridge_adapter.py
de616acfacdc85fd5f4e7be32ef27df5c5f852b6d3f2d85fd62958854b966538  out/g32s-20261018T222029Z/python/b2/tests/test_sim_assert.py
3eca10211e8f8ad109068488a7b36abe2dabe07d9b138ea0b341e7800619ab7d  out/g32s-20261018T222029Z/python/b2/tests/test_t1n_follow_continue.py
07f6494a730c4a18c090fed7dd121ace0497d78ce417fae7bb20b7890a3fce88  out/g32s-20261018T222029Z/python/b2/tests/test_t500_native_rebase.py
2984ee9064bd7cabe30ece19f7cf422deccdf32b84293553464a3fe0699f17f8  out/g32s-20261018T222029Z/python/b2/tests/test_t506_r4_policy_and_tightening.py
7ab01ee27ff960349363d3aeb5b51818dab5c9f46156a4ba52aa2566744522c8  out/g32s-20261018T222029Z/python/b2/tests/test_t518_native_loader_authority.py
a13632aa784d889d518f29e8a7e85d1cf3f0a1f537e8ea528269d6686f3a271f  out/g32s-20261018T222029Z/python/b2/tests/test_t538_nonce_authority.py
8d7a250dde722b3c78f87c366ea5414c53ac5174390155727f8ce7a8dd03d097  out/g32s-20261018T222029Z/python/b2/tests/test_t545_two_attempt_serial_sender.py
daa844b7cf46471fad3b198ac797ad8907da5fd467808244ba672e6f7959cfd4  out/g32s-20261018T222029Z/python/b2/tests/test_t566_counterexamples.py
049df101e7781f12f659926d9ce3712f7542eb1fdb1788d72d719b611b6f7d4e  out/g32s-20261018T222029Z/python/b2/tests/test_t566_r7_contract.py
9743eeb34e0655d10ea7b74cac6dc9d1b946b10a447a21a4f0b9c24d6d710ea6  out/g32s-20261018T222029Z/python/b2/tests/test_t579_complete_cli.py
fe8e8307ca2ff9d21843c5a7bffdb1a96788e61455ee267705bfd1b7aec3f6b4  out/g32s-20261018T222029Z/python/b2/tests/test_t595_scope_removed.py
f6d701e66fd1544e560445c8e81c5b9f6b071cafaa59b525763530964e9a38ca  out/g32s-20261018T222029Z/python/extension_genesis.py
04bc01176b6b04988398ffe4e936f23298a58afd61757788f7adb8fc43eade28  out/g32s-20261018T222029Z/python/g2_common.py
055a82f2faf1c75a120729df0505266619cee25657c83167e6e7377f04253ecd  out/g32s-20261018T222029Z/python/g2_lease_issuer.py
a7d5ef90ca49ebbc1f7055b8d7a3e41415596d1d3f2ceb583c522fda7bba2481  out/g32s-20261018T222029Z/python/g2_reconcile.py
b4d9e0e733187293dd4d542b10bab7c9c2a510f19327337278b067111d315334  out/g32s-20261018T222029Z/python/make_code_registry.py
1a549dfa010efce8248cc041b398c41715b8f1b7e4e17fbe71181e8036e24cd7  out/g32s-20261018T222029Z/python/r2_digest.py
ee718983be2df8a08df516df72697ebcb817cd77a61a97edd28aded3c6dcc228  out/g32s-20261018T222029Z/python/run_issuer.sh
8aa4e123a171184c23f317358f4d206edbb39ec7d33520567731a55d4eb565aa  out/g32s-20261018T222029Z/python/run_reconcile.sh
e6cc945e06d96599157ff064c8f55334c53f6b4183a7e3ab6e11b45d4ad619fa  out/g32s-20261018T222029Z/t1p-cutover-g32s.sh
39a3b639c3e6f8af1f4c8d004207918bf43f8c610cd59f9dbaa6adfec148c54d  out/g32s-20261018T222029Z/tools/g32_configs.py
c36408aded4784b61e980bc11786cf9b13640c0682567676b2b045a0aaec9b4e  out/g32s-20261018T225742Z.tar
979d7c19994301320cd7743320877d7cc4d29674d4e47d63cdd35b0cf8d87d87  out/g32s-20261018T225742Z.tar.sha256
57f71872ddee21649e20fd6b3ef66cdb617df81e0a169cb09d44a585d53275bd  out/g32s-20261018T225742Z/SHA256SUMS
d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4  out/g32s-20261018T225742Z/bin/g2-live-shadow
560a74d57a3ea07e526cb44ddf311f55c42ab5d1bbbc15ac1deb8e8faf47be62  out/g32s-20261018T225742Z/bin/start-live-shadow.sh
5108abc3f1d416e3c6aaf3a5305d050f606ac59eae8b0056fb08648b5661c8ac  out/g32s-20261018T225742Z/config/code-registry.json
c395744692a65af09545f6873bc41f794d4d9e90f192a2c3de31c187abf4221d  out/g32s-20261018T225742Z/config/deploy-params.json
9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a  out/g32s-20261018T225742Z/config/evidence.jsonl
a4a6fdcbf0e9b7ae31a36e5746d67008a80f409a80a5a76b0e29506f725ac5e9  out/g32s-20261018T225742Z/config/g2-python.readonly.json
a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832  out/g32s-20261018T225742Z/config/layouts.json
0238a6d9ec919e1da4acf31a062332d4b58f9d5d099df579623d004cd751cb61  out/g32s-20261018T225742Z/config/live-shadow.conf
c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff  out/g32s-20261018T225742Z/config/observation_allowlist.json
8d7613a45c7e17b5cc512ffa49a6a8fec24c0be91759271bcb3c6a785c5d73e2  out/g32s-20261018T225742Z/config/sender-config.readonly.json
8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e  out/g32s-20261018T225742Z/config/universe.json
5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65  out/g32s-20261018T225742Z/config/v2_fee_table.toml
1b312bd30342251f1652d9770225106432bcc1cdacfbe4f702399eeb6abb74c4  out/g32s-20261018T225742Z/materials/FREEZE-RECORD.json
72cc026a79ad0573af14b498a7b639a6757077b357870eeb4ae8c1705985197d  out/g32s-20261018T225742Z/materials/FROZEN-SOURCE-MANIFEST.sha256
a0cc87692f74e4a56974db6b2c30b76de507101a94b178bdc9dcbd5ff034fc93  out/g32s-20261018T225742Z/materials/T570-EVIDENCE-MANIFEST.sha256
947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd  out/g32s-20261018T225742Z/materials/T570-PACKAGE-SHA256SUMS
019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306  out/g32s-20261018T225742Z/materials/T570-SOURCE-MANIFEST.sha256
de46a5bda8a708fa43deda530b6d30c047dce2dd674906a5a4c724a7f874cacf  out/g32s-20261018T225742Z/materials/T590-ROOT-INTAKE.json
507e7273582114989089c77a6eb5492fcef67ed53e291db4a6bbcf65cbe8b7db  out/g32s-20261018T225742Z/materials/T590-review.json
21f25e8eba74f1745368a6a81190b52443fa082e387892dd7689541e2e3f799c  out/g32s-20261018T225742Z/materials/g2_sender.rs.frozen
68c24e07baa0b98bc8d5e295bdb3196f353d8a0eb00bb4620de0156c333b34ae  out/g32s-20261018T225742Z/materials/monitor_first10_r2.py
efae150efcdebc25e0cbe4755fc5120b897bba64574f85a0fa8be328929c9056  out/g32s-20261018T225742Z/materials/old-pid-identity-check.py
936bb02ad766495049138551c685c5efbf11aac03baa22ab3f6750ec558ff632  out/g32s-20261018T225742Z/materials/post-stop-zero-check.py
da21fbc0c1da9bd6863a011919d7d973611d236f8cf45b3045e521e82717bb86  out/g32s-20261018T225742Z/materials/preflight.py
875efecf89c756c8a82e3052cb4124551a8061fe063675a7dd026454e346ff2d  out/g32s-20261018T225742Z/materials/python-manifest.json
72f100ddccdf906ca1a50e331105bc00af891b766f72e5baed3a412071284fcd  out/g32s-20261018T225742Z/python/B2-COPY-MANIFEST.sha256
8d58ec817502833bcdf1a6121792c0f090824f97d45215c6d08d1b7fe62d6625  out/g32s-20261018T225742Z/python/b2/arb_candidate.py
c2f34daf5eb8a572d12244e4abdb6fb5c42eedf90451d4d81796c2a4a8fb8877  out/g32s-20261018T225742Z/python/b2/arb_runtime_adapter.py
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T225742Z/python/b2/base/create_entrypoint-audited-reference.py
9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd  out/g32s-20261018T225742Z/python/b2/base/early_smoke.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T225742Z/python/b2/base/head_gate.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T225742Z/python/b2/base/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T225742Z/python/b2/base/r2_sender.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T225742Z/python/b2/base/runtime.bin
ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b  out/g32s-20261018T225742Z/python/b2/create_entrypoint.py
d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9  out/g32s-20261018T225742Z/python/b2/frozen_bridge.py
dbe0452de71e0df3e2f1a8a4a460bd9752cbc721ddc8ecc64e1f7805aad02b7c  out/g32s-20261018T225742Z/python/b2/frozen_bridge_binding.py
5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac  out/g32s-20261018T225742Z/python/b2/head_gate.py
789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d  out/g32s-20261018T225742Z/python/b2/initcode.bin
8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8  out/g32s-20261018T225742Z/python/b2/native_ledger_rebuild.py
62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59  out/g32s-20261018T225742Z/python/b2/native_wei.py
98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262  out/g32s-20261018T225742Z/python/b2/r2_sender.py
580f472bd4cd9ed717745330fbb341ef2036e22b601c4d707491b3342760f48e  out/g32s-20261018T225742Z/python/b2/r7_batch.py
fff24bc987e7228def8cbd36c18d9266b35ea83f699152980183e5995fa48c5b  out/g32s-20261018T225742Z/python/b2/record_inputs.py
adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4  out/g32s-20261018T225742Z/python/b2/runtime.bin
dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e  out/g32s-20261018T225742Z/python/b2/sender_primitive.py
34da2a6ebfbadf08f8e503e780f3070a285e28015f1a70e1aaae45db30596472  out/g32s-20261018T225742Z/python/b2/sim_assert.py
bb022dfac7bb902b5735e75bdb6e452eeebbc75f10871851062e33339e87f893  out/g32s-20261018T225742Z/python/b2/tests/offline_cli_entry.py
0dce17984272d105a71b4977b9e67faa382f8751ceff92c173e2150548af6961  out/g32s-20261018T225742Z/python/b2/tests/synthetic_scope_support.py
9853cc9d3215b3091cb1da107b4ef76ecb8807ce4f1fc63de8ca11c996836c6a  out/g32s-20261018T225742Z/python/b2/tests/test_bridge_integration.py
34e5385b8afdb767363f317292cd52a1a90ab33df52aa2fde4af0f6c8d663595  out/g32s-20261018T225742Z/python/b2/tests/test_runtime_bridge_adapter.py
de616acfacdc85fd5f4e7be32ef27df5c5f852b6d3f2d85fd62958854b966538  out/g32s-20261018T225742Z/python/b2/tests/test_sim_assert.py
3eca10211e8f8ad109068488a7b36abe2dabe07d9b138ea0b341e7800619ab7d  out/g32s-20261018T225742Z/python/b2/tests/test_t1n_follow_continue.py
07f6494a730c4a18c090fed7dd121ace0497d78ce417fae7bb20b7890a3fce88  out/g32s-20261018T225742Z/python/b2/tests/test_t500_native_rebase.py
2984ee9064bd7cabe30ece19f7cf422deccdf32b84293553464a3fe0699f17f8  out/g32s-20261018T225742Z/python/b2/tests/test_t506_r4_policy_and_tightening.py
7ab01ee27ff960349363d3aeb5b51818dab5c9f46156a4ba52aa2566744522c8  out/g32s-20261018T225742Z/python/b2/tests/test_t518_native_loader_authority.py
a13632aa784d889d518f29e8a7e85d1cf3f0a1f537e8ea528269d6686f3a271f  out/g32s-20261018T225742Z/python/b2/tests/test_t538_nonce_authority.py
8d7a250dde722b3c78f87c366ea5414c53ac5174390155727f8ce7a8dd03d097  out/g32s-20261018T225742Z/python/b2/tests/test_t545_two_attempt_serial_sender.py
daa844b7cf46471fad3b198ac797ad8907da5fd467808244ba672e6f7959cfd4  out/g32s-20261018T225742Z/python/b2/tests/test_t566_counterexamples.py
049df101e7781f12f659926d9ce3712f7542eb1fdb1788d72d719b611b6f7d4e  out/g32s-20261018T225742Z/python/b2/tests/test_t566_r7_contract.py
9743eeb34e0655d10ea7b74cac6dc9d1b946b10a447a21a4f0b9c24d6d710ea6  out/g32s-20261018T225742Z/python/b2/tests/test_t579_complete_cli.py
fe8e8307ca2ff9d21843c5a7bffdb1a96788e61455ee267705bfd1b7aec3f6b4  out/g32s-20261018T225742Z/python/b2/tests/test_t595_scope_removed.py
f6d701e66fd1544e560445c8e81c5b9f6b071cafaa59b525763530964e9a38ca  out/g32s-20261018T225742Z/python/extension_genesis.py
04bc01176b6b04988398ffe4e936f23298a58afd61757788f7adb8fc43eade28  out/g32s-20261018T225742Z/python/g2_common.py
055a82f2faf1c75a120729df0505266619cee25657c83167e6e7377f04253ecd  out/g32s-20261018T225742Z/python/g2_lease_issuer.py
a7d5ef90ca49ebbc1f7055b8d7a3e41415596d1d3f2ceb583c522fda7bba2481  out/g32s-20261018T225742Z/python/g2_reconcile.py
b4d9e0e733187293dd4d542b10bab7c9c2a510f19327337278b067111d315334  out/g32s-20261018T225742Z/python/make_code_registry.py
1a549dfa010efce8248cc041b398c41715b8f1b7e4e17fbe71181e8036e24cd7  out/g32s-20261018T225742Z/python/r2_digest.py
ee718983be2df8a08df516df72697ebcb817cd77a61a97edd28aded3c6dcc228  out/g32s-20261018T225742Z/python/run_issuer.sh
8aa4e123a171184c23f317358f4d206edbb39ec7d33520567731a55d4eb565aa  out/g32s-20261018T225742Z/python/run_reconcile.sh
d13170f5ee069884c6f86e7daa154f5484ee3d7e5f4a517d7cc7eef9dcbc688c  out/g32s-20261018T225742Z/t1p-cutover-g32s.sh
39a3b639c3e6f8af1f4c8d004207918bf43f8c610cd59f9dbaa6adfec148c54d  out/g32s-20261018T225742Z/tools/g32_configs.py
```

## 8. 追加：一级裁定（2026-10-18T19:5xZ）的实现与验证

### 8.1 BLOCKER-1 → `pkg-template/materials/monitor_live_r3.py`（`--live-monitor live-r3`，推荐）
- 以 `monitor_first10_r2.py` 为底，做了 +105/−14 行的最小改动，每处都标了 `T1P live-r3`。生成它的是一个可复核的替换脚本（只做精确子串替换，每处断言唯一命中）。
- **不再 TERM 的情况**：单纯的 `submit_attempts` 或 `broadcast_count` > 0。r2 里的 `{key}_nonzero`、`rollup_submit_or_broadcast_nonzero`、`submit_nonzero` 三条已去掉。
- **新增的停止原因**：它们会锁存，之后走 r2 原有的那一次带身份复核的 SIGTERM。
  - 单个事件里 `submit_attempts` 或 `broadcast_count` 大于 1（`*_gt1_single_event`）。
  - 本 run 累计 broadcast 超过上限（`run_broadcast_total_gt_cap`）：
    - 累计值 = max(事件 `broadcast_count` 之和, rollup `totals.broadcast_count` 的最大值)；Rust 的 rollup totals 是 run 累计的 `self.*`。
    - 上限 = runtime-config 的 `caps.max_submit_started` = 20，等于 b2 `MAX_SUBMIT_STARTED_PER_BATCH`；沙盒 M4a 实测读到 20。
    - 读不到时报 `UNKNOWN:broadcast_cap_TODO_tier1`，`BROADCAST_CAP_TODO_TIER1` 留给一级填。
  - 生产扩展账本的完整行里出现 `stop`、`unknown` 或 `aborted`（`extension_ledger_stopped`）。b2 的语义是这三种行都会让账本 stopped。正在写入、还没换行的最后一行不参与判断。
- **对账器不在**：只往 alerts 写 `ALERT:reconcile_not_running_no_restart`。alerts 本来就不进入 stop_reasons，所以不会 TERM，也不会重启任何东西。
- **其余一字不改**：单测用 `ast.get_source_segment` 逐字节比对 23 个函数和类（身份、TERM、rollup、暂停、JsonlTail、summary、ss 计数等），8 个阈值常量全部相同。`evaluate_sample` 在 4×4×3×2 样本 × 3 种斜率下，与 r2 的输出逐条相同，唯一差别是去掉了 `submit_nonzero` 那条。
- **附带发现，未修改**：r2 监护在 `slope_latched=True` 且 `rss_mib=None` 时会抛 TypeError。`main` 总是传 /proc 的 VmRSS 浮点数，所以只是理论问题。live-r3 保持了相同行为，单测已把它固定下来，交一级决定是否另修。
- **接线**：
  - freeze 的 `--live-monitor live-r3|as-is|none` 对 live 必填；live-r3 会把 `monitor_live_r3.py` 放进包里，包里只有这一个监护；`MONITOR_REL` 渲染进 cutover，同时写进 FREEZE-RECORD。
  - cutover 的 package_checks、BASE 检查、新包监护的 glob、GO 第 9 步、ROLLBACK 停新监护，都改用 `MONITOR_REL`。旧包的监护仍是 r2 那个。
  - 监护日志写到 `<run>/monitor-live-r3.jsonl`，首行记录上限、账本路径和对账器脚本路径。

### 8.2 submit 目录规则（依据 W3 Rust 源：`g2_sender.rs` `def40838…`、`g2_stage_a_runtime.rs` `143b958a…`，19:5xZ 读）
R1 钱包锁父目录必须 0700 且属我（`CONFIG_WALLET_LOCK_DIR_INVALID`，首个租约时 `open_private_append` 再核一次）；R2 锁文件 0600、属我、nlink 1，且必须存在（b2 `WalletLock`）；R3 sock 目录 0700；R4 intents 目录 0700；R5 `runs/` 组和其他人不可写。**扩展账本的父目录没有目录规则**（`ExtLedger::open_mode` 只核文件），所以 `t1m-first-round-20261018/` 的 0755 不需要改，DRY 只打 INFO。签名钥文件只有文件规则，本工具不 stat secrets，由 `--check-sender-config` 覆盖。

全部写进了 `g32_configs.py check --variant live`，输出为 `submit rule R1..R5` 的 OK/FAIL 行，R1 FAIL 时附带"需用户批准后一次性 `chmod 700 /home/ubuntu/ohio_research`（脚本不会自动 chmod）"。另外两变体都核 `G2_HOST_LEDGER_DIR` 为 0700（启动脚本的规则）。README S2.0-4/4a 加了规则表、只读预检命令、chmod 步骤和可逆方法。

### 8.3 新增沙盒结果（`sandbox-final-4`，95/95）
沙盒盒树的权限按一级在盒上的实测设置：`ohio_research` 为 0775，`t1m-first-round` 为 0755，`probe-wallet.lock` 为 0600。

| id | 场景 | 结果 |
|---|---|---|
| D0a | live DRY 用盒上实测权限 | rc=2 `FAIL submit rule R1 … /home/ubuntu/ohio_research dir mode=0o775 … chmod 700 /home/ubuntu/ohio_research` |
| D0b | 同一次运行 | `INFO extension-ledger parent dir: no Rust/b2 directory rule … mode=0o755`（不算 FAIL） |
| D0c | 同一次运行 | 恰好只有 1 条 FAIL，即 R1 |
| D0d | readonly 不受 0775 影响（与 g32r 在盒上照常运行一致） | OK |
| — | 模拟"用户批准的一次性 chmod 700"之后 | 基线 B1–B8 全部 OK/PASS |
| N12a–b | 锁文件为 0644，或锁文件缺失 | FAIL R2 |
| N12c | intents 目录为 0755 | FAIL R4 |
| N12d | sock 目录为 0755 | FAIL R3 |
| N12e | `runs/` 为 0775 | FAIL R5 |
| N12f–g | host-ledger 目录为 0755 | readonly 和 live 都 FAIL |
| M1a–f | live-r3 包内容 | 包里只有 `monitor_live_r3.py`；BASE 已渲染；cutover 中 `MONITOR_REL` 与 `LIVE_MONITOR="live-r3"` 正确；readonly 包仍是 r2 监护；FREEZE-RECORD 记了 monitor |
| M2 | `--live-monitor bogus` | rc=64 |
| M3 | `--live-monitor as-is` | 仍可冻结，rc=0，包内是 r2 监护 |
| M4a | 用包内渲染后的监护（路径映射）读盒树 | 上限 = 20 |
| M4b–d | 同上，账本三种状态 | 干净账本：无停止原因；追加 `reserve`（在途）：**不**停；追加 `stop` 行：`extension_ledger_stopped` |
| M4e–f | 对账器在与不在 | 不在只得 `ALERT:reconcile_not_running_no_restart`；在则无告警 |
| M5 | `tests/test_monitor_live_r3.py` | 16/16 OK |

首版的 69 项全部保留且仍然通过，live 主冻结改用 `--live-monitor live-r3`。staging-r3 在运行前后 sha 不变，也没有产生 `__pycache__`。

### 8.4 FIX3 二进制探针（只读使用，不改动它）
`staging-r3/frozen/g2-live-shadow`（`5e7d5715…`，aarch64 static，含 `check-sender-config` 字符串）由他人在 19:57Z 放入。我用它加快照源码，在 scratchpad 做了一次 readonly freeze 演练：auto 模式得到 `CHECK_SCFG=1 (src=1 bin=1)`，cutover 中渲染为 `CHECK_SCFG="1"`，r2 摘要 `ad0cbfff…`。这只用于演示 auto 路径能通；快照源码是否就是构建它的源码，未核。正式 freeze 要等一级生成正式源码清单、并对齐 CSC_ARGS 之后。

## 9. 再追加：独审 #4（`reports/R3-REVIEW-4.md`）的一级裁定（2026-10-18T20:4xZ–20:57Z）

### 9.1 SF-1：源码清单覆盖全部编译输入，另加 dep-file 闸
- **新范围**：`freeze.sh` 的 `src_manifest()` 改为 `worktree/` 下的全部文件，只排除 `target*/` 构建目录和杂物（`.DS_Store`、`._*`、`__pycache__`、`.pytest_cache`、`*.pyc`），另加原有的 python 部分。范围从 160 个文件扩大到 **307 个**：rh_core 18、rh_discovery 20、rh_hotpath 30、rh_preexec 159、rh_quote 22、rust_fastpath 11、config 2，加 python 45。`run-sandbox.sh` 的快照使用同一口径。
- **`--dep-file` 闸**（`tools/g32_depfile.py`，只在 Mac 上用，不进包）。以下任一情况都会拒绝：
  - `.d` 里没有 g2-live-shadow 的规则；
  - `.d` 的 target 不是 `--binary` 那个文件（按 sha 比）；
  - 某个输入在 dep-root 之外；
  - 某个**存在的**输入不在清单里；
  - 某个输入的 mtime 晚于 `.d`。
  不存在的输入记为 ABSENT 放行。FREEZE-RECORD 会写入 `dep_file` 和 `dep_file_gate`。`SOURCE-MANIFEST --dep-file` 只列出覆盖情况，不核 target。
- **对真实 FIX3 构建的实测**（`target-aarch64/.../g2-live-shadow.d`，sha `f77c900c…`；FIX3 二进制 `5e7d5715…`）：
  - **66** 个编译输入里 **65** 个在清单内；唯一的例外是 ABSENT 的 `worktree/.git/HEAD`。它是 `rh_hotpath/build.rs` 的 rerun-if-changed；W3 不是 git 仓库，所以 `GIT_COMMIT` 为空，详见 README §4b。
  - 清单里另有 242 个文件不是编译输入，其中 81 个是 `rh_preexec/{rh_core,rh_quote,rh_hotpath,rust_fastpath}` 下不参与编译的旧副本。它们仍然被钉死。
  - W3 里没有任何文件比 `.d` 新，所以当前源码就是这次构建的输入。
- **用审阅者的场景复现**：如果仍用旧口径的清单（只有 rh_preexec 和 python），dep-file 闸会报 **40** 个 `BUILD_INPUT_NOT_IN_MANIFEST`（rh_core 5、rh_discovery 7、rh_hotpath 14、rh_quote 7、rust_fastpath 5、config 2），第一条就是 `worktree/rh_quote/src/leg_quote.rs`。审阅者在一个 63 输入的 `.d` 上数到 38；本次 `.d` 是 66 个输入。
- **影响一级 20:18Z 的那次冻结**：`staging-r3/FIX3-SOURCE-MANIFEST.sha256`（`54e7941f…`）是旧口径。新 freeze 会直接以 "W3 sources != --source-manifest" 拒绝它（SF1n）。重冻 g32s 之前，要用新工具重新生成清单。SOURCE-MANIFEST 从不覆盖已有文件，所以需要换一个新文件名，例如 `FIX3-SOURCE-MANIFEST-r3b.sha256`，并带上 `--dep-file`。

### 9.2 SF-2：live GO 的 live-r3 监护闸（exit 25）
- 位置：GO 第 9b 步，在 exit 23 检查之后、起对账器之前。这一步只在 `LIVE_MONITOR=live-r3` 时存在。
- 做法：最多等 30 s，直到 `<run>/monitor-live-r3.jsonl` 出现首行样本，然后要求：
  - 监护进程仍然存活；
  - 首行 `live_r3.broadcast_cap` 是整数且等于 20；
  - `extension_ledger` 等于 sender 配置里的账本路径；
  - `extension_ledger_error` 为 null；
  - 首个样本里没有可执行的停止原因。
- 不满足任何一项就 **exit 25，对账器和签发器都不起**。核对逻辑 `PYMG` 是渲染后 cutover 里的原文，只读。
- 沙盒用例 U5a–j：
  - 正常情况通过；
  - 以下各种情况都被拒：上限为 null 或 19、账本为 null 或路径不符、还没有样本、首个样本已经有停止原因、日志读不到；
  - exit 25 在 "GO 10a reconcile" 之前，后者又在 "GO 10b issuer" 之前；
  - readonly cutover 里没有这段闸。

### 9.3 A-2 缓解：`PRECHECK_SUBMIT_URL=1`（live DRY，默认关）
- `tools/g32_submit_probe.py` 只放进 live 包。它用 sender 配置里的 UA 向 submit_url 发 1 次 `eth_chainId`，核对结果是 4663。不重试，不跟随重定向，不走代理，超时 10 s。
- 只在 DRY 里运行；在 GO 里设了也会被忽略（打 WARN）；不设时打 INFO。
- README S2.3 写明：GO 之前由一级或用户显式开一次。并说明了局限：Python 用的是 OpenSSL，不是 Rust 的 TLS 栈。
- **沙盒里没有发出任何网络请求**：
  - U6a 是 5 项离线单测（`validate()` 和 `--dry-print`）；
  - U6b–c：live 包里有这个工具，readonly 包里没有；
  - U6d：调用处被 `MODE = DRY` 包住；
  - U6e：在 live 包上用 `--dry-print`，输出 `sent:false`，UA 为 `rh-c2-sender-r2/1.0`。

### 9.4 A-3：事件文件上限（已写进 README §4b）
依据 W3 源：`g2_contract.rs` `95b0b447…` 的 `BoundedEventWriter`，`g2_live_shadow.rs` `aba33fb8…` 的 :167、:1593、:1643。
- **上限**：`--events-max-mb` 默认 2048，启动脚本不改它；`events.jsonl` 和 `nodestate-events.jsonl` 每个 run 各自 2048 MiB。
- **撞上限后**：非 would-send 行被**静默跳过**（`:134 continue`，没有计数）；不轮转，不退出。
- **would-send 行照写**：每一笔真实 submit 的事件都是 `NODESTATE_WOULD_SEND`，所以仍然可见。
- **上限之外的丢行**：通道只有 1 个槽位，`try_send` 满了就丢，任何行都可能丢，计数只在退出 summary 里。
- **rollup 兜底为 0**：本构建里 rollup 的 submit/broadcast totals 从来没有累加（没有 `+=`）。
- **对监护的影响**：撞上限后，按事件判断节点暂停的规则会失明，而且没有告警；live-r3 的累计值可能偏小。结论是**不会误 TERM，可能该停不停**；主闸仍是 Rust 的批次上限和 b2 账本的 20 笔上限。可选缓解（换 run，或改用账本里 submit_started 的行数计上限）留给一级裁定。
- **增速**：只能用独审的估算（单 `sender_idle` 一项约 6.6 MB/h）。整行增速需要在盒上实测，README 里给了命令。

### 9.5 复跑结果（`sandbox-final-7`，126/126）
- 原有 95 项全部通过。
- 新增 31 项：SF1a–p 共 16 项（包括用真实 FIX3 二进制加真实 `.d` 冻结，`dep-file gate OK: 66 build inputs, 65 in the manifest, 1 absent on disk`）；U5a–j 共 10 项；U6a–e 共 5 项。
- 运行前后 staging-r3 中我的文件 sha 不变，也没有产生 `__pycache__`。
- 我没有删除任何东西，只新建或修改了自己的文件。

## 10. 再追加：A-3 缓解 2（一级 2026-10-18T20:5xZ 裁定）——live-r3 累计上限加入账本计数

### 10.1 改动（只动了 `pkg-template/materials/monitor_live_r3.py`，sha `20a0570b…`；相对 r2 现为 +124/−14 行）
- **新函数 `ledger_scan(ledger_path)`**：一次只读扫描，返回停止原因、告警和 `submit_started` 行数。
  - 只算完整行，正在写入的最后一行不算。
  - 账本读不到或有坏行时，行数为 None，告警仍是原来的 `UNKNOWN:extension_ledger*`。
  - 原来的 `ledger_stop_reasons` 保留，内部改为调用它，行为不变。
- **新函数 `live_cap_reasons(state, ledger_submit_started, cap)`**：
  - 累计值 = max(本 run 事件里的 broadcast 之和, rollup 合计最大值, 账本 `submit_started` 行数)。最后一项只在行数可读时参与。
  - 累计值超过 20（`caps.max_submit_started`）时，给出 `run_broadcast_total_gt_cap`。
  - 上限读不到时，仍然只报 `UNKNOWN:broadcast_cap_TODO_tier1`，不 TERM。
- **main 里的顺序改为**：先扫账本（停止原因加行数），再算上限，最后做对账器检查。每个样本的 `live_r3` 字段新增 `event_broadcast_total` 和 `ledger_submit_started`。
- **为什么要加账本计数**（A-3）：Rust 在每次 submit 之前先往账本写一行 `submit_started`。这个计数是**批次口径**，不受事件文件 1 槽写入通道丢行的影响，也不受 2048 MiB 上限的影响。所以事件行丢失时，上限规则不再失明。
- **没有动的部分**：首行头部记录不变，所以 cutover 的 SF-2 闸（exit 25）不受影响；r2 原样保留的函数和阈值仍逐字节相同（单测核过）。readonly 包不带这个监护，所以一级正在冻结的 g32s 不受影响。freeze.sh、cutover.sh 以及 pkg-template 里的其他文件 sha 都没变。

### 10.2 验证（`sandbox-final-8`，**130/130**；`tests/test_monitor_live_r3.py` **20/20**）

| id | 场景 | 结果 |
|---|---|---|
| 单测 LedgerBackedCap ① | 两笔完整 attempt | 计 2；正在写入的那行不计；坏行或读不到时为 None |
| 单测 LedgerBackedCap ② | **事件只剩 3 行（18 行被丢），账本有 21 个 `submit_started`** | `(["run_broadcast_total_gt_cap"], [], 21)`；只看事件则 `([], [])`，会漏掉 |
| 单测 LedgerBackedCap ③ | 几种边界 | 账本正好 20：不停；账本 None 且事件 21：退回事件计数，TERM；账本 None 且事件 5：不停；rollup 22 时取 22；上限 None：只报 UNKNOWN |
| 单测 LedgerBackedCap ④ | main 的顺序 | 先 `ledger_scan`，再 `live_cap_reasons` |
| M4g | 用包内渲染后的监护读盒树（路径映射），干净账本 | `ledgercap 0 [[], [], 3]` |
| **M4h** | 账本追加 21 笔合成的完整 attempt，事件计数 3 | `ledgercap 21 [["run_broadcast_total_gt_cap"], [], 21]` |
| M4i | 同一份账本按"账本已停"规则检查 | 不触发（没有 stop/unknown/aborted 行） |
| M4j | 账本读不到，事件计数 21 | `ledgercap None [["run_broadcast_total_gt_cap"], [], 21]` |

原有 126 项全部仍然通过，新增的 4 项是 M4g–j。staging-r3 在运行前后（A 组文件）sha 不变，也没有产生 `__pycache__`。

### 10.3 本次变化的文件 sha
```
20a0570bb83c71cd01602f9debb266436e82a1e273da9a2deca5c964bc6a332a  pkg-template/materials/monitor_live_r3.py
8400a7d1e0b50f275a130c95024bc94dd44413d510402c79f82512d148dd4fa2  tests/test_monitor_live_r3.py
36578752f28bbc8d3e49efc2b6eae367b4469135cfed65e4510030813afff000  sandbox/run-sandbox.sh
7df497d79e7c20106da344ac0c55b33d830a4a44bb06abd3bc808c6b2c332fcd  README-CUTOVER-R3.md
```
**仍然存在的局限**：撞上 2048 MiB 上限之后，"按事件判断节点暂停"那条规则会失明（README §4b）。这次的改动不覆盖这一点。

## 11. 再追加：上实盘前的文书工具、独审 #5b NIT、证据 layout = new-dir（2026-10-18T23:0xZ–23:3xZ）

### 11.1 终审记录工具 `tools/g32_final_record.py`（只在 Mac 上用，不进包）
- **形状**：严格按 b2 `verify_final_level1_binding`（`python/b2/arb_runtime_adapter.py` L475-538；T1N STAGING-PREREQS §6 B4）。产物包括：
  - `final-level1-record.json`（schema `t566-level1-final-binding/v1`）；
  - ART 记录（`t1p-level1-art-record/v1`，内含完整的绑定计划）；
  - commit 记录（`t566-commit-binding/v1`）；
  - source manifest，即包内 `FROZEN-SOURCE-MANIFEST` 的逐字节副本；
  - readonly 和 live 两份逐字命令文件；
  - `UPLOAD-LIST.txt`。
- **两阶段**：先 `art`，一级把 ART 记录逐字节提交进 ART 仓库，再 `record --art-commit`。`record` 会复算绑定计划，与 `art` 时不同就以 `PLAN_CHANGED_SINCE_ART` 拒绝；它还在本地跑 `git show <commit>:<relpath>`，与 ART 记录不同字节就拒绝。
- **`commit_sha256` 的口径**：b2 只核两边相等，不规定内容。这里定为 ART commit 原始对象 `git cat-file commit` 的 sha256，定义写进了 commit 记录。
- **host_files 的范围**：
  - 每个包：SHA256SUMS、二进制、启动脚本、conf、两份配置、登记表、deploy-params、python 清单、源码清单、FREEZE-RECORD、监护、cutover、run 脚本、tools。每一项都与包内 SHA256SUMS 交叉核对。
  - staging：runtime-config、live 包 python 配置所指的证据清单（即 `evidence-r3`）、four-inputs、attempt-history、原生账本。
  - 用户授权原文：只算 sha，不解析内容。
  - 两份逐字命令。
  - 生产账本、钱包锁、`sender/`、`runs/`、`logs/` 等会变化的文件，拒绝绑定。
- **正式模式会拒绝**：生成时间不晚于授权原文的 mtime；带 SYNTHETIC 或占位标记；作者与评审是同一人；缺少三项必需先决条件；包冻结时没过 dep-file 闸；live 命令里没有授权 sha 或没有 g32L 的 GO。另外，`g32_configs.py` 的 live check 在没有 `--sandbox-root` 时会拒绝合成记录。
- **验证**：
  - 单测 `tests/test_final_record.py` 15/15，正例用真实 b2 核过。
  - 沙盒 FR1–5：工具生成的合成记录放到 runtime-config 指定的路径后，`g32_live_preflight --mode full` PASS（`verify_final_level1_binding OK`）。
  - 负例：
    - 摘要不符：工具层报 `R2_DIGEST_NOT_EXPECTED`；拿真实 g32s-225742Z（`3a38ba1e…`）出的记录去对沙盒 g32L，报 `FINAL_LEVEL1_REVIEW_NOT_ACCEPTED_OR_SOURCE_MISMATCH`。
    - 授权 sha 不符：工具层报 `AUTH_SHA256_MISMATCH`；记录出具后改动原文，报 `FILE_REFERENCE_SHA_MISMATCH`。
    - host_files 缺项：工具层报 `REQUIRED_HOST_FILE_MISSING`；盒上缺一个已列出的文件，报 `FILE_REFERENCE_MISSING_OR_UNKNOWN`。
    - 正式模式遇到合成 ID：拒绝。

### 11.2 证据重出工具 `tools/g32_regen_evidence.py`（只在 Mac 上用，不进包）
- **来源**：以 T1N 的 `tools-t1n/gen_staging_b2.py`（`a2e33d67…`）为底，`source()` 和 `evidence()` 的写法不变，用冻结的 b2 `canonical_json`。
- **改动**：只把 `readonly_review` 的占位（`UNKNOWN_NEEDS_USER` / `READONLY-REVIEW-PLACEHOLDER-B2`）换成真实输入，即 reviewer_id、评审原件及其 sha、verdict、blockers。
- **其余 8 份**：先核对 sha 与旧清单一致，再逐字节沿用。
- **自检**：写完后用冻结的 b2 跑 `load_config` 和 `load_evidence_bundle`。
- **`CHANGES.json`**：列出变化的 sha、`runtime-config` 不变（`beb54bd3`，它不引用证据）、旧清单 sha `2fce78d9` 被钉住的位置，以及后续步骤。
- **验证**：单测 6/6。沙盒 EV1–6：
  - **`validate_staging_b2.py` 0 FAIL**：in-place 叠加的副本 16 项 OK；把 new-dir 清单换进副本，也是 0 FAIL。
  - 负例全部按预期拒绝：已有证据被改、正式模式下的占位 reviewer、reviewer 等于作者、b2 摘要不符。

### 11.3 独审 #5b NIT R39-N-2 与 SF1 改用 R3-9
- **R39-N-2**：正式 FREEZE（readonly 与 live）缺 `--dep-file` 就以 rc=64 拒绝；只有 `--allow-no-dep-file` 才放行，且记入 FREEZE-RECORD 的 `dep_file_override_allow_none: true`；两者互斥。沙盒 SF1q/r/s 覆盖。沙盒里用 FIX2 占位二进制的冻结都显式加了 `--allow-no-dep-file`。
- **SF1d/m/o 改用 R3-9**：W3 `target-aarch64-r3-9/.../g2-live-shadow.d`（`21693efd…`，target 是 `d63597ec…`），二进制用 `staging-r3/frozen-r3-9/g2-live-shadow`（`d63597ec…`）。结果：66 个编译输入里 65 个在清单内，另 1 个是 ABSENT 的 `.git/HEAD`。当前 W3 源码与 g32s-225742Z 的冻结清单逐行一致。

### 11.4 一级裁定 layout = new-dir：live 变体的证据清单覆盖项
- **deploy-params**：`variants.live` 新增两项：
  - `staging_files_rel_override.evidence_manifest = evidence-r3/evidence-manifest.json`；
  - `pinned_sha256_override.evidence_manifest`，当前为占位 `TODO_TIER1_SET_FROM_g32_regen_evidence_CHANGES_JSON`。
  
  只允许覆盖 `evidence_manifest` 这一个键；路径和钉值两项必须同时给。readonly 变体不受影响，共用钉值 `2fce78d9` 不变。
- **代码**：
  - `g32_configs.py`：gen、cross_check、check 都改用每个变体自己的有效路径和钉值（`effective_staging`）。gen 要求覆盖钉值是 64 位 hex，且不等于旧钉值。
  - `freeze.sh`：live 变体在占位没改时以 rc=64 拒绝；FREEZE-RECORD 记下 `evidence_manifest` 路径。
  - `g32_regen_evidence.py`：`follow_up` 直接写出要改的 deploy-params 键和新 sha。
- **沙盒做法**：先用合成评审重出 `evidence-r3`（`e1734cd4…`）；再用一份钉了这个 sha 的 staging-r3 副本冻结 g32L；盒树里只**新增** `evidence-r3/`。
- **你点名的三种情况**：
  - **g32L 指向新清单，PASS**（EVR1a–d）：python 配置和 FREEZE-RECORD 都指向 `evidence-r3`；check 输出 `OK box evidence_manifest sha pinned …/evidence-r3/… want e1734cd4`；preflight PASS。
  - **g32L 误指旧清单，FAIL**：
    - EVR3：真实 staging-r3 的占位钉值会让 live 冻结以 rc=64 被拒；
    - EVR4：覆盖钉值等于旧 sha 时，gen 报 BLOCKED；
    - EVR5：路径覆盖错指 `evidence/`、钉值为新 sha 时，冻结本身能过，但盒上 DRY 报 `FAIL box evidence_manifest sha pinned …/evidence/… want e1734cd4`。
  - **g32s DRY 不受影响**（EVR2a–c）：g32s 的 python 配置仍指向 `evidence/`；check 输出 `OK … want 2fce78d9`；盒上旧清单仍是 `2fce78d9…`。
- **隔离演示**（EV5）：如果把 `evidence/` 原地改掉，只有 g32s 的钉值会 FAIL；new-dir 的 g32L check 和 preflight 照样通过。

### 11.5 复跑结果
- `sandbox-final-11`：**176/176**。其中原有 130 项全部通过；新增 46 项：SF1q–s、FR1–5 加 FRN1–4、EV1–6 加 EVN1–4 加 EV5、EVR1–5。
- 单测：`test_final_record` 15、`test_regen_evidence` 6、`test_monitor_live_r3` 20、`test_submit_probe` 5，全部 OK。
- **本轮全程没有删除任何文件**：测试的临时目录、沙盒里的移除操作、freeze 的渲染临时文件，都改成了保留或挪开。
- 没有被分类器拦。
- **还缺的**：
  - 正式的终审记录与证据重出，要等用户贴出授权原文、非作者 readonly 评审原件和三项先决条件原件就位后才能出；
  - 一级需要把新清单 sha 填进 deploy-params，然后冻结 g32L；
  - 盒上需要 git 和 ART 仓库。

## 12. 再追加：独审 #6（`reports/R3-REVIEW-6.md`，ACCEPT_WITH_FINDINGS）的一级裁定（2026-10-18T23:5xZ–2026-10-19T00:09Z）

只改了 `staging-r3/` 和本报告。没有连网，没有 ssh，没有读钥，没有删除任何文件（挪开一律用 `mv`）。没有被分类器拦。

### 12.1 R6-SF-1（必修）：沙盒/合成的 readonly_review 证据不能进正式记录，也过不了盒上 live DRY
- **统一的判定规则**（`review_evidence_problems(doc, src)`，三个工具各有一份，逐字同义，`tests/test_final_record.py` 的 `SameRuleEverywhere` 拿 10 种输入对照，三处结论必须一致）：
  - 证据文档和它的 source 的**字段值**里不能有 SYNTHETIC、SANDBOX、UNKNOWN_NEEDS_USER、PLACEHOLDER、TODO（不分大小写，递归扫 dict/list）；
  - 两份的 verdict ∈ {ACCEPT, ACCEPT_WITH_FINDINGS}，blockers 是整数 0（`True` 不算）；
  - reviewer_id 非空且 ≠ author_id；source 的 `fields` 里 reviewer_id / author_id / reviewed_candidate_sha256 与文档一致。
- **`g32_final_record.py`**：按绑定的 `evidence_manifest` 打开 `evidence.readonly_review` 指向的文档和它的 `source_files[0]`。正式模式不合规就拒 `REVIEW_EVIDENCE_NOT_PRODUCTION (R6-SF-1)`，什么都不写；绑定计划里新增 `readonly_review_evidence {path, reviewer_id, verdict, blockers, production}`。
- **`g32_configs.py check --variant live`**（不带 `--sandbox-root` 时就是盒上口径）：同一规则核 python 配置 `evidence_manifest` 指向的证据，输出 `OK/FAIL R6-SF-1 …`；终审记录 `synthetic: true` 或 ID/mode/note 带标记也 FAIL。只有 Mac 沙盒可用 `--allow-synthetic` 把两者降为 INFO，而且它必须和 `--sandbox-root` 同时出现，否则 FAIL 并失效。
- **`g32_regen_evidence.py`**：正式模式在写文件前用同一规则核产物（`FORMAL_PRODUCT_NOT_A_PRODUCTION_REVIEW`）；输出新增 `production_review` / `production_problems`，合成模式恒为 false。
- **负例**（沙盒 regen 证据被拒）：
  - R6a/b/c：严格 check（不带 `--allow-synthetic`）对沙盒 g32L：`FAIL R6-SF-1 …`、`FAIL final-level1-record.json is a SYNTHETIC/sandbox record`，且 FAIL 只有这 2 行；R6d：readonly 严格 check 不受影响（OK）；
  - R6e：`--allow-synthetic` 不带 `--sandbox-root` → `FAIL --allow-synthetic is only valid together with --sandbox-root`；
  - R6l/m/n/n2：用 R3-9 二进制 + dep-file + live-r3 + CSC=1 冻出一份够格的 g32L（叠在 SF1m 的 R3-9 g32s 上，r2 摘要 `3a38ba1e…`），正式 `art` 对沙盒重出的证据 → `REVIEW_EVIDENCE_NOT_PRODUCTION (R6-SF-1) …/evidence-r3/readonly_review.json`，输出目录不存在；
  - R6f：合成重出的产物 `production_review: false`。
- **正例**（防止误拒）：R6i 正式重出（原件文件名干净，正文故意引用了全部 5 个标记字串）→ `production_review: true`；R6j 把它换进盒树后严格 check 输出 `OK R6-SF-1`（同时 R6k 的钉值 FAIL，说明真实 g32L 必须在正式重出之后再冻）；R6o/o2 同一份 g32L 对正式证据跑正式 `art` → `ART_WRITTEN`，绑定计划 `"production": true`。换进去的目录事后 `mv` 回原样，B6–B8 基线重跑通过。

### 12.2 A-1：GO 的授权必须是终审记录绑定的那份（exit 26）
- **`cutover.sh`**（只在 `#@IF live` 块里）：sha 自洽检查之后，从 `runtime-config.json` 取 `final_level1_record_path`，用 `record_auth_gate` 要求 `LIVE_AUTH_FILE` 和 `LIVE_AUTH_SHA256` **都**等于记录的 `user_authorization.path` / `.sha256`；不等或记录读不出就 `exit 26`，位置在取 `.cutover.lock`、写日志、GO 1/10 之前，所以什么都没动。
- **`g32_configs.py`**：给了授权文件时（DRY 可选、GO 的 `--require-live-auth` 必有）增加 `R6-A-1 LIVE_AUTH_FILE/SHA256 == final-level1-record user_authorization (path + sha)`。
- **负例/正例**：
  - N4e/N4f：另一份自洽的授权文件 `user-auth-2.txt` → `FAIL R6-A-1`，且是唯一的 FAIL；P4b：记录绑定的那份 → OK（沙盒手工记录现在也带 `user_authorization`）；
  - R6p/q：工具出具的记录同样 OK / FAIL；
  - R6r–v：从**渲染后的** g32L cutover 抽出 `record_auth_gate` 实跑：匹配 rc 0；另一份授权 rc 1；sha 对、路径不对 rc 1；记录里没有 `user_authorization` rc 1；记录读不出 rc 1；
  - R6w：静态核 sha 检查 < `exit 26` < `exec 7>`（锁）< `GO 1/10`；R6x：readonly cutover 里没有这段，也没有 exit 26。

### 12.3 NIT
- **N-1 / N-4 标记扫描**：三处统一为不分大小写，并加上 SANDBOX。只扫结构化字段值和 ID：正式 ID（作者、评审）、先决条件**标签**、regen 的 reviewer_id / author_id / 评审原件**文件名**、readonly_review 证据 JSON 的字段值。先决条件原件和评审原件的**正文不扫**（单测：正文含标记的先决条件和评审原件在正式模式下都能通过）。
- **N-2**：正式 `g32_final_record` 必须给 `--expect-r2-digest`（`FORMAL_NEEDS_--expect-r2-digest`，FRN4b），live 包的 FREEZE-RECORD 必须 `live_monitor = live-r3` 且 `check_sender_config = 1`（单测覆盖 as-is 和 CSC=0 两种情况），并保留原来的 dep-file 闸要求（FRN4c）。
- **N-3**：README S1.0、S1.1、S2.1 的示例改为 `R39-SOURCE-MANIFEST.sha256`、W3 `target-aarch64-r3-9/aarch64-unknown-linux-musl/release/g2-live-shadow.d`、`frozen-r3-9/g2-live-shadow`（`d63597ec…`）。沙盒 R6l 就是按这组参数冻出 live 包，通过。
- **N-5**：沙盒负例副本改用 `s3copy`，只复制 freeze 读的 `freeze.sh code-registry.json cutover.sh deploy-params.json inherit-g31h pkg-template tools`。一次沙盒的 `neg/` 从 871 MB 降到 336 MB（剩下的主要是各负例的冻结产物）。

### 12.4 README 已知限制（§4b）
- **A-2**：正式模式"记录晚于授权"比较的是 Mac 上授权原文副本的 mtime，只是 sanity check；真正的约束是 sha 绑定加 R6-A-1。
- **A-3**：先决条件的 PASS 是一级的人工责任，工具只核 sha 和标签，不读内容。
- **A-4**：记录出具后，被绑的盒上文件（原生账本、旧 `evidence/` 的 8 份、`evidence-r3/`、runtime-config、four-inputs、attempt-history、授权原文、命令文件、`final-level1-r3/`、包内被绑文件、ART commit）都不得再变，否则签发器会粘滞停发；巡检将按绑定计划的 `host_files` 核这些 sha。

### 12.5 复跑结果
- 单测（全部 OK）：`test_final_record` **19**（+4：R6-SF-1 正式拒 6 种、N-2 三种、标记大小写与正文、三处规则一致）；`test_regen_evidence` **7**（+1；改了原件扫描的用例：正文带标记现在可以通过，文件名带标记被拒）；`test_monitor_live_r3` 20；`test_submit_probe` 5。
- `sandbox-final-13`（scratchpad）：**207/207**，`TOTAL expected=207 unexpected=0`。原有 176 项全部通过：`chk` 现在默认带 `--allow-synthetic`，FR3b 的期望文字随之更新，FRN4 补上了 `--expect-r2-digest`。新增 31 项：P4b、N4e/f、FRN4b/c、R6a–R6x（含 R6n2、R6o2）。
- 运行期间代码没有变：开跑前（00:05:05Z）`run-sandbox.sh` 最后一次写入，其余代码文件的 sha 和开跑前的快照一致；之后只改了 README 和本报告。
- 和上一轮（sandbox-final-11）对比，渲染出的 readonly cutover 除包名和两个配置 sha（配置里含包路径）外逐字节相同。readonly 变体不受本轮改动影响。
- **第一次复跑（sandbox-final-12）有 6 项 UNEXPECTED，都出在测试脚本本身**：
  - 够格 g32L 叠在了占位二进制的 g32s 上，而 r2 摘要绑定二进制，所以对不上（freeze 正确拒绝），连带后面 4 项一起失败；
  - R6w 的 `index("exit 26")` 先命中了注释里的同一个字串。
  - 两处都只改了测试脚本，第二次复跑 207/207。

### 12.6 本轮变化的文件 sha（其余文件与 §7 的 23:28:02Z 版相同）
```
e5b21d8f2ae9dcdb09d7c0b094fa4cd7e337de4b183f41c6c2b921a09d8bb716  cutover.sh
00ddaa903be28a64962041939bd36b52dd3e2cbb5f81855b309aafecd69140de  tools/g32_configs.py
77e2523183ba102afd57a2680fffe91813e34aa7f26c16c1a4ddc2c32402660e  tools/g32_final_record.py
fb7310461dd26474943f1e80cbe441e3632cdd60ac8d37a3eee3e2701db78c25  tools/g32_regen_evidence.py
d4bb81c51fef8a5c7297b1b5e343d2a6d9110d39de24ae24f1d29966a14d937b  tests/test_final_record.py
7ff6401191f35d42d2395d8f02aa66a3316d87fa2d2449c5bb627c373bcdaff4  tests/test_regen_evidence.py
80fd6dc9712a8b95cda4c413152d4ac573d20c26e7d98fad68f074772f56ab02  sandbox/run-sandbox.sh
53baa9ac6b70db89d9af279ab09d71f9dd15804814810bdfb763890da3e29442  README-CUTOVER-R3.md
```
- 不变：`freeze.sh` `572086d6…`、`deploy-params.json` `ea96bc10…`（live 覆盖钉值仍是占位 `TODO_TIER1_SET_FROM_g32_regen_evidence_CHANGES_JSON`）、`monitor_live_r3.py` `20a0570b…`、`g32_live_preflight.py` `d71f732b…`、`g32_depfile.py` `623c69cd…`、`g32_submit_probe.py` `ab41c2d3…`。
- 已冻出的 `out/g32s-20261018T225742Z` 不受影响（C 组逐行相同）。它包里带的是旧版 `g32_configs.py`，但 R6 的检查只在 live 口径里，g32L 冻结时会带上新版。
- **还缺的**（同 §11.5）：正式证据重出、填 deploy-params 钉值、冻 g32L、用户授权原文、正式终审记录、盒上 git 与 ART 仓库。

## 13. 再追加：首次实盘"首笔即停"（一级 2026-10-19 裁定 `--live-monitor as-is`）

依据：用户授权原文（sha `f9c83df7…`）第 10 条"首笔成交或回滚后先停，等我看过再继续"。只改了 staging-r3/ 和本报告；没连网，没 ssh，没读钥，没删任何文件，也没被分类器拦。

### 13.1 `tools/g32_final_record.py`
- 新开关 `--allow-live-monitor-as-is`。只有在正式模式显式给出时，才接受 `live_monitor=as-is`；CSC=1、dep-file 闸、`--expect-r2-digest`、R6-SF-1 的要求都不变。`none` 一律拒绝。
- 不给开关时维持原来的拒绝，拒绝码后面加了提示 `as-is only with --allow-live-monitor-as-is`。
- 绑定计划和记录都写 `live_monitor`（取 live 包的值）和 `allow_live_monitor_as_is`；`packages[]` 每一项也带 `live_monitor`。
- 开关是绑定计划的一部分，`art` 和 `record` 两个阶段都要给。只在 `record` 漏掉会被拒（单测覆盖）。

### 13.2 `cutover.sh`（live GO）
- **GO 9b as-is 监护闸**（`LIVE_MONITOR=as-is` 时；与 SF-2 对应）：
  - 等待：最多 30 s，直到 `<run>/monitor-first10-r2.jsonl` 出现首行样本。
  - 要求：监护进程存活；首个样本有 `stop_reasons` 列表，且其中只有 `UNKNOWN:` 开头的项；还没有 `term` 行，也没有 `alert` 行（r2 监护写出 alert 后就退出监护）。
  - 任何一项不满足：**exit 25**，对账器和签发器都不起。
- DRY 计划行改成写明 TERM 之后各进程的行为。GO 结束时提示巡检 cron 先不要重新打开。
- readonly 的渲染结果不受影响（AS12j）。

### 13.3 TERM 之后各进程的行为（依据 W3 源码；只读）
- **事件行的写出时机**：Rust 在 `send()` 返回 `submitted=true` 之后，才写 `submit_attempts=1` 的事件行（`g2_live_shadow.rs:1214`）。所以 TERM 一定落在账本 `submitted` 之后。最晚是下一次 20 s 采样。
- **对账器**：继续收尾。Rust 退出后（socket 拒连且钱包锁空闲），它在钱包锁下用 b2 `ArbExtensionLedger.append` 自己写 `settled`，或者按 Y3 写 `aborted` / `unknown`+`stop`。它不发交易。
- **签发器：不退出，也不会报错退出**（`run()` 只在 RSS 超限时以 3 退出）。它每 10 s 评估一次，账本一变也会立刻评估：
  - 未结算时记 `withheld PREVIOUS_ATTEMPT_NOT_SETTLED`；
  - 账本 stopped/unknown 时记 `withheld LEDGER_UNKNOWN_OR_STOPPED`；
  - 结算后会先写一行 `issued`（这一行写在发送之前），紧接着写 `send_failed UDS_SEND_FAILED`，两行 sequence 相同。没有任何租约被送达，也不影响收尾。
- **巡检**：如果被重新打开，它会尝试重启 Rust，但启动脚本和 Rust 都会以 `INTENTS_DIR_NOT_EMPTY` 拒启。

### 13.4 残余风险（已写进 README S2.7）
1. **≤20 s 窗口内可能出现第 2 笔**：结算后签发器会立刻发新租约（`max_sends=1`），TERM 到达之前 Rust 可能再发一笔。上限仍由 b2 兜底。
2. **事件行被 1 槽通道丢掉，as-is 监护就不会 TERM**（A-3）：rollup 计数在本构建里也不累加，没有别的兜底。README 要求一级在 GO 后盯账本：出现第一行 `submitted` 后，30 s 内还没有 `term` 行，就跑 ROLLBACK。
3. **提交失败（unknown）不会触发 TERM**：但账本会 `stop`，Rust 自己 halt，签发器拒发，不会再有下一笔。
4. **TERM 落在第 2 笔进行中**：由对账器按 Y3 收尾。

### 13.5 验证
- 单测：`test_final_record` **20**（+1：`test_formal_as_is_only_with_switch`）。它覆盖六种情况：不给开关时拒绝；带开关但 CSC=0、`none`、没有 dep 闸、没有 `--expect-r2-digest`，都拒绝；带开关时完整走完 art+record，并通过 b2 `verify_final_level1_binding`，记录写明 `as-is`/`true`；只在 record 阶段漏掉开关时拒绝；live-r3 包的记录写明 `live-r3`/`false`。其余三套单测 7、20、5 都通过。
- `sandbox-final-15`：**229/229**（`TOTAL expected=229 unexpected=0`）。原有 207 项全部通过，新增 22 项：
  - AS1–AS5：用 R3-9 二进制 + dep-file + CSC=1 冻出 as-is g32L。渲染后 `LIVE_MONITOR="as-is"`、`MONITOR_REL="materials/monitor_first10_r2.py"`；闸的顺序是 `exit 25` < `GO 10a reconcile` < `GO 10b issuer`；`bash -n` 通过。
  - AS6/6b：这个包的盒上 DRY 只有 1 个 FAIL，就是 runbook (d)。原因是沙盒盒树里的记录绑的是占位二进制的摘要，属预期。
  - AS7–AS11：正式 art 不给开关时被拒；给开关时 art 和 record 都写出，计划和记录里写着 `as-is True`、`synthetic False`。
  - AS12a–j：从渲染后的 cutover 抽出 PYMGA 实跑。正常样本 rc=0。以下几种都 rc=2：没有样本、首样本带 `submit_attempts_nonzero`、带 `connections_9642_gt1`、已有 `term` 行、已有 `alert` 行、没有 `stop_reasons`、日志读不到。readonly cutover 里没有这段。
- 第一次复跑（`sandbox-final-14`）的唯一 UNEXPECTED 是 AS6 的期望写错了：它原本期望 OK，而盒树里的记录本来就是另一个摘要。改成"只 FAIL runbook (d)"之后，第二次复跑 229/229。
- 运行期间代码没有变：开跑前的 sha 快照与跑完后一致（`CODE_UNCHANGED_DURING_RUN`）。之后只改了 README 的两个计数，和本报告。

### 13.6 本轮变化的文件 sha（其余与 §12.6 相同）
```
87fe5579a450d9b7ce1c607e2db89909b06980722038cd2ecc63460e6a2ecbdc  cutover.sh
c964ae1a5b97171883a73a6a5bcaf145732dca450143630e6de451284c288f29  tools/g32_final_record.py
94fca332aa0aa28c0315602ebacf3986f32ad6b6af64c675c28cbfa1a24065c7  tests/test_final_record.py
42ff3fcc256c688a28e2895349cd7e75a31198082ed0ef9bf2be1200e2765d4c  sandbox/run-sandbox.sh
511df3f496c8119ae243bc6139933168ed445ccac96913fff7a556944a8ccea6  README-CUTOVER-R3.md
```
- 未做（按要求留到下一轮）：cutover 的 `OLD_KIND=g32L`，也就是 as-is g32L 直接换到 live-r3 g32L。README S2.7 写明了现在的做法：先 ROLLBACK 回 g32s，再按 S2 走一次 GO，换上 live-r3 包。
