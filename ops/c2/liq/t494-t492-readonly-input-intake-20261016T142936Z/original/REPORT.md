# T492 新双角色资格+完整readonly输入装配报告

## 1. 任务执行与裁决状态
- **任务编号**: T492
- **任务角色**: 装配执行器（非资金代码作者）
- **执行环境**: agy2 (gemini-3.8-flash native high), Tier 1 Attempt 1
- **装配最终裁决状态**: `READY_FOR_T1J_READONLY_ARGV_REVIEW`
- **实盘机部署基础路径**: `/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z` (权限 `0700`)
- **本地证据产物根路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t492-readonly-assembly-20261016T140535Z/evidence-t492-20261016T140535Z`
- **控制器目录**: `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t492-smoke-dualrole-readonly-assembly-20261016T140535Z`
- **安全红线遵守记录**:
  - 0 RPC / 0 key 读取 / 0 生产锁 / 0 账本写 / 0 签发 / 0 生产 CLI
  - 联网仅限已知实盘机 SSH (ubuntu@18.188.1.151) 单条复用 ControlMaster 连接
  - 无任何 rm/unlink/shutil.rmtree/os.remove 破坏性操作，未碰 shadow/producer 服务

---

## 2. 生产账本只读核验与终态追加事实
- **生产账本路径**: `/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl`
- **核验阶段状态转变**:
  1. **初始探查状态**: 8 行，SHA256 为 `a479103bbaaef568ad4f69d09e2cd47f2a420445f2f66a3efea8dd619a7495de`，末尾为 `seq 7 unknown`。本执行器坚守规则：不自行追加、不改生产文件、绝不假装 READY。
  2. **t2 生产追加后终态**: t2 在实盘机完成 terminal-append 追加后，账本变为 **9 行**，状态由 `WAIT_APPEND` 真实推进至 `READY_FOR_T1J_READONLY_ARGV_REVIEW`。
- **终态账本 SHA256**: `1094b19c3dc96e9707f36b4008859c69ad7abf5b835d79563466618cc58546a2`
- **生产账本行数**: 9 行
- **复制至只读验证副本**: `/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/verification/readonly-ledger.jsonl`
- **复制前后生产账本 SHA 恒等性**: 经实机核验 `assert production.read_bytes() == before` 完全一致，生产账本 0 篡改。
- **追加事件 (seq 8) 详情**:
  - `event`: `not_submitted`
  - `failure_code`: `FINAL_SIGN_COST_CAP_BOUNDARY`
  - `event_sha256`: `d77a1299856a370393220ee251b8bbc213c853d9c716e0d5c087252d26204d8e`
  - `evidence_sha256`: `3be5ae2f2b34a7d44bff248eb1be6bfaf8a3119c612b1b228d38f681de254aeb`
  - `nonce_after`: 319
  - `balance_after_wei`: 1798090000727195
  - `previous_event_sha256`: `3deb68c17fd949da265a94f3e2d7bcf6f6ba78f87e06f357fa2d8314fbb9f3c1` (原 seq 7 unknown)
- **永久证据索引路径 (不移动/不绕过)**:
  - 目录: `/home/ubuntu/ohio_research/rh-native-wei-ledger.not-submitted-evidence-t472-final-sign-boundary/`
  - `original-failure-report.md`: `89c1e146a7ceba7018bce1789c7e10e5dd43c5eb122b235a435c44de8a399eea`
  - `live-out-absence-observation.json`: `3f8f16aba5d6f76faaef17ded45dba0d184d1402686f708360fdda1da863648a`
  - `readonly-reconciliation.json`: `d6f5be1bcf19a9ddc9eb48a34f3a75f22057ca5b04f586b1ca6d1b914470077c`
  - `stop-union-observation.json`: `6961ca50689cccafcdb5c9132fa3a8b92965f9ec6871e7d299a50fbc8b8424f3`

---

## 3. 冻结候选材料与 410 Manifest 闭环
- **候选来源**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z`
- **候选 Manifest**: `SOURCE-MANIFEST-T045-FINAL.json`
  - SHA256: `62c066c2a78dcda4c50ab4f72bc737306765cb78ad15e7edd29a2e12e445d4db`
  - 成员数: 410 项，按清单完整提取至 `stage/package`，带 SOURCE manifest，0 历史夹具修补，不改动代码及配置。
- **三大核心哈希**:
  - `early_smoke.py`: `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`
  - `native_wei.py`: `62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59`
  - `append_t472_final_sign_boundary_once.py`: `d42acd0b3154da38c7f2c8a45a81cd56c49150f8a82afc9c69ac6ac063224021`

---

## 4. 双角色资格与 18 Canonical Bindings 真实闭环
- **18 键规范化哈希 (full_stage_bindings canonical SHA256)**:
  `68faf421f546579f345288af34acbbe549b2329a4cd68580698ddd5c78a96460`
- **信任根 (trusted_root)**:
  - 路径: `REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md`
  - SHA256: `908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130`
- **角色 1: 独立审查 (independent_review)**
  - 来源: `ops/c2/liq/reviews/C2-SMOKE-T488-FINAL62C-20261016T135645Z/`
  - wrapper SHA256: `13d810e4926ab00de5ccdcce920770ed772df3350caf29936b38409792a29a24`
  - raw SHA256: `665bb40c5bd60b3cb3f399b162742b2bf9825c25e8cb0a208a461d3cf6692411`
  - 真实 Git commit: `935ea7dfe6550e514d96cd380af78b0b2166a09e`
  - 真实审者: `01a14428-863f-78d0-ae17-d25a66eea116`
  - 校验器 PID: 56327
- **角色 2: Level-1 审查 (level1_review)**
  - 来源: 真实 Git commit `9865cd13722162b1a3ff3edeb05aa12c3a9f73aa` 逐 blob 提取之 7 个原件
  - review SHA256: `fb20b3377966b880227a18c5338c839735d6f8def700bba992af24690d930f39`
  - 真实审者: `67dbd492-8304-42be-a0a9-613acd43382b`
  - 校验器 PID: 73503
  - dispatch SHA256: `c25ad9d04b0b0f09917582ea49225d17d2920f99bb15ef82cc231caa970bc9cc`
  - output SHA256: `dbb88f2a6ddd47a0f4569b511baf7c882c173622ff197c03e146d5b24aee3128`
- **资格判定结果**: `SmokeQualification.check()` 返回 `state: ACCEPT`, `reasons: []`, 闭环通过。

---

## 5. 四材料与 Gas 审核说明
- **四材料哈希**:
  - `gas-plan.json`: `4cadf641c1e677cda1d1d9c969cf6b4f38eed19680ed82d2ab6d8520bdcc2923`
  - `asset-plan.json`: `acf8168769045b450b83755ab3743b74d517a9a4076214fd4b421a4d0d8c782a`
  - `deployment-evidence.json`: `4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf`
  - `cross-sender-ledger.json`: `afa452f2eb448962893556094949d9d99c362ae9129c39d14fafef705d3dfb1f`
- **Gas 审核原件与规则**:
  - 真实 commit: `4711117525ec946be0349f404ba22f9d17853efa`
  - review SHA256: `87c9624af15082e649faf8c34469b9be4aa1226f336a135d1e67fb74eba50d12`
  - rules SHA256: `45e5024d549a6ea08665805c6432ff3bc07fda77fab171377182ce6def6a7f8f`
  - `verify_review_provenance` 校验真实有效。

---

## 6. 当日 Proof 与 Evaluate 适用说明
- **当日 Proof 文件**: `daily-bootstrap-proof.json`
  - 文件 SHA256: `dc3ffa651f09afc31ec198ce2ebccf0f782dc83b63eeb48374c17294922829b7`
  - 逻辑 Proof SHA256: `7d36f1a2386bbd798fe858547ca4818bfa6c88849bca02d0cfd6639c4d92eb9c`
  - baseline_nonce: 319, covered_through_nonce: 319, envelope_spent_wei: 70145101650000
  - 硬过期: `2026-10-17T00:00:00Z`
- **Nonce 319 Evaluate 机制**:
  - 当 `observed_latest == state['next_nonce'] == 319` 时，本地账本自含完整 hash 链，`evaluate` 按照设计不覆盖应用 daily_proof (`daily_proof = None`)，防止回退或重置现有合法账本。

---

## 7. 独立 Git 审查库最小闭包
- **Git 对象总数**: 24 个（包含两角色及 Gas 审查的 3 个真实 commit、各级 tree 及最终 blob）
- **索引清单**: `git-objects/INDEX-T492.json`
- **实机导入验证**: 经 `git hash-object -t <type> -w --stdin` 逐一校验，OID 100% 匹配。

---

## 8. 精确命令行准备 (EXACT-COMMANDS.json)
- **命令工作目录 (CWD)**: `/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/package`
- **解释器**: `/home/ubuntu/probe_venv/bin/python3`
- **授权文件与范围**:
  - 授权原文: `RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md`
  - SHA256: `5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b`
  - 授权窗口至: `2026-10-21T19:38:20Z`
  - key 引用方式: 纯字符串引用 `/home/ubuntu/rh/secrets/probe_key`，0 读取 / 0 复制 / 0 stat
- **只读模式命令行**:
  ```bash
  /home/ubuntu/probe_venv/bin/python3 /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/package/early_smoke_entry.py --mode readonly --out /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/verification/readonly-out-001 --gas-plan /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/gas-plan.json --asset-plan /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/asset-plan.json --deployment-evidence /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/deployment-evidence.json --cross-sender-ledger /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/cross-sender-ledger.json --qualification /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/qualification-manifest.json --authorization /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/package/RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md --key-file /home/ubuntu/rh/secrets/probe_key --enable-live --ledger /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/verification/readonly-ledger.jsonl --lock /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/verification/readonly-wallet.lock
  ```
- **未来 Live 命令行 (仅准备，绝不执行)**:
  ```bash
  /home/ubuntu/probe_venv/bin/python3 /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/package/early_smoke_entry.py --mode live --out /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/execution/live-out-001 --gas-plan /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/gas-plan.json --asset-plan /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/asset-plan.json --deployment-evidence /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/deployment-evidence.json --cross-sender-ledger /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/cross-sender-ledger.json --qualification /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/inputs/qualification-manifest.json --authorization /home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/package/RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md --key-file /home/ubuntu/rh/secrets/probe_key --enable-live --ledger /home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl --lock /home/ubuntu/ohio_research/probe-wallet.lock
  ```
- **严格四差机械核验**:
  1. `--mode`: `readonly` vs `live`
  2. `--out`: `/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/verification/readonly-out-001` vs `/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/execution/live-out-001` (两路径均未创建且唯一)
  3. `--ledger`: `/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/verification/readonly-ledger.jsonl` vs `/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl`
  4. `--lock`: `/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z/verification/readonly-wallet.lock` vs `/home/ubuntu/ohio_research/probe-wallet.lock`

---

## 9. 交付文件清单与哈希摘要
| 文件名 | SHA256 | 说明 |
| :--- | :--- | :--- |
| `EXACT-COMMANDS.json` | `702222ddb12d1d29a03c7c04cf572139dd0baef6a10a9a22f523a523a5098839` | 精确执行与未执行参数规格 |
| `INPUT-FILES-SHA256.json` | `ffda81b15624c6d9056bf19cd7ac76c2345ba544ba9e937010570d4560b3f13e` | 全量 476 文件装配清单与哈希 |
| `install-readonly-inputs.py` | `272733367c648861e742db1d76f239527f3375feb2e23892a8dd794eb9e2c513` | 实机只读解包与全套静态验证执行器 |
| `INPUT-STATIC-CHECK.json` | `43bbcb5fd2295724385149c5fd99beace8c236acfba005936af51188078d1e3b` | 实盘机实测静态核验输出 |
| `INPUT-STATIC-CHECK.exit` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` | 实机退出码 (0) |
| `INPUT-STATIC-CHECK.stdout` | `7a6b5196a6eb0ecd3bd478a175ed2642c5a2f3173c2bd2db84f6f568c4caf3b5` | 实机标准输出记录 |
| `INPUT-STATIC-CHECK.stderr` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | 实机标准错误记录 (空) |
| `LOCAL-STATIC-CHECK.json` | `927eb16cb77d17577b676d39d87012ddcfccd5e096cbf60224e74376289a3706` | 本地硬阻断静态验证结果 |
| `readonly-inputs.tar` | `29dd8a68e5f418764f2783d806576790d16e3460a99d063e8d34bd2ef6131c03` | 完整装配输入打包归档 (2.6MB) |
| `production-ledger-snapshot-9lines.jsonl` | `1094b19c3dc96e9707f36b4008859c69ad7abf5b835d79563466618cc58546a2` | 实盘 9 行账本只读副本镜像 |

---

## 10. 下游移交与就绪声明
本装配执行器已全面完成本地与实盘机环境部署及静态函数核验。
所有输入材料、资格链、四材料、当日 proof、独立 Git 对象及实盘 9 行账本副本均已严密就绪。
当前系统处于 `READY_FOR_T1J_READONLY_ARGV_REVIEW`，静待 T1J 进行只读 argv 审核；审核通过后方由 t2 决定是否执行只读命令。本执行器不对 t2 发出任何执行调用。
