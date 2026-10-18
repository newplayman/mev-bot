# T1O 一级裁定记录（发送端第二版）

| 时间 (UTC) | 事项 | 裁定 | 依据 |
|---|---|---|---|
| 2026-10-18 15:4xZ | V2 腿 | 首轮仅纯 V3，`allowed_venues=[3]`，`approved_pools` 与 R9.1 43 池逐字逐序一致 | R9.1 原文 |
| 2026-10-18 15:5xZ | 55 码哈希核对口径 | 逐候选、路线闭包子集（池∪代币∪登记实现+EIP-1967 槽）、第三并发批 C、绑候选 block_hash；不采用每块全量 | 顾问补充 4.1 同意 |
| 2026-10-18 16:3xZ | 费率上限倍数 | 维持已审 b2 口径 `prepared_max = 3×baseFee`；储备 5e12（用户已批）下白名单 5/5、全部 18/18 过地板，不需新参数 | `reports/FEE-FLOOR-PASSRATE.md` |
| 2026-10-18 17:2xZ | Python 未决 1：stop 已投递但 Rust 未落账 | 不自动重发，只每 30 s 告警（避免重复 CLOSEOUT_UNKNOWN 让 Rust 写第二条 unknown 破坏 b2 重放） | `python/CHANGES-R2-FIX1-PY.md` |
| 同上 | Python 未决 2：Y3 扩展 | 采纳：仅 `reserve` 未 `signed` 的也补写 `aborted`；补写 `aborted` 前加链上 nonce 闸，nonce 已被消耗则不释放预留、等人工 | 同上（更保守，与 b2 状态机一致） |
| 同上 | Python 未决 3：Rust 在线时卡住的在途笔 | 写入运行手册：账本有未终结尝试时，先停 Rust，让 reconcile 收尾，再重启 Rust | 同上 |
| 2026-10-18 17:4xZ | Rust 未决：提示自身内容错（形状/nonce/tx 不符/确认<15） | 采纳：立即 stop+halt（只有"节点读不到"才等待） | `CHANGES-R2-FIX1-RUST.md` §4 |
| 同上 | Rust 未决：无 attempt_id 的 stop | 采纳：立即停止接受租约/候选；**第 2 轮补**：halt 状态下仍继续处理在途 settle；Python 直写路径在账本 stopped 时仍允许为在途 `submitted` 补写 `settled`（b2 `load()` 的 settled 分支不查 stopped，允许） | 防止 submitted+stop 永不闭环 |
| 同上 | Rust 未决：R10 是否核 ArbExecutedN 第 3 字 ≥ minProfit | **第 2 轮加**：与 b2 `verify_receipt` 同口径 | b2 L1756–1758 |
| 同上 | Rust 未决：`SendMode::SignOnlyThrowaway` 为库内公开值 | 接受：生产 CLI 构造不到，且 genesis schema 白名单兜底 | — |
| 同上 | Rust 未决：intents 目录随 work_dir | 接受：Python Y4 扫描 `intents_root`（=Rust allowed-root）下全部 run 的 `intents/`，部署配置对齐 | — |
| 2026-10-18 18:2xZ | Python FIX2 未决 1：Rust readonly 收 `level1_ok=false` 能否走到 would-sign | 由 Rust Z13 单测 + 实盘机 readonly 实跑验证 | — |
| 同上 | Python FIX2 未决 2：等回执期间 RPC 传输错误仍立即 CLOSEOUT_UNKNOWN | **下一轮（上线前）改为与超时同口径，最多重试 3 次**；readonly 阶段不运行 reconcile，不阻塞 readonly | 与 Rust R10 瞬时语义一致 |
| 同上 | Python FIX2 未决 3：两份配置一致性 | 由打包 `freeze.sh` 从单一来源同时生成 Rust `SenderConfig` 与 `g2-python-config`，并在 DRY 中逐字段比对 `intents_dir`/`budget_sock_path`/账本路径 | — |
| 2026-10-18 18:5xZ | Rust FIX2 未决：固定 `intents_dir` 后 submit 重启遇残留 intent 拒启（`INTENTS_DIR_NOT_EMPTY`） | 选 (a)：**不改 stage-A 安全语义**；运行手册加步骤"重启 submit 前确认账本全部 attempt 终结，再把 intent 文件移入归档目录"；readonly 不产生 intent 不受影响 | `CHANGES-R2-FIX2-RUST.md` |
| 2026-10-18 18:3xZ | 独审 #3 需关注-1：登记表池哈希口径 | **已核 MATCH**：3 池 + 2 代币在锚块 0x567af3d 与 latest 上 `keccak256(eth_getCode)` 全等于登记值（家用归档节点只读）。池代码 45 字节 = EIP-1167 最小代理，实现地址内嵌于代码，故代码哈希同时钉住实现 | 一级实测 |
| 同上 | 独审 #3 总裁定 | ACCEPT_WITH_FINDINGS（0 BLOCKER / 0 SHOULD-FIX）；需关注-2（探针临时文件与账本同盘）、需关注-3（`idle_yields` 记录）与 NIT-1–4 交下一任，在上线前小修轮处理 | `reports/R2-REVIEW-3.md` |
| 2026-10-18 18:4xZ | 打包 TODO-3：readonly 配置 `wallet_lock_path` | 采纳：用 `readonly_state` 的 readonly 锁，readonly 配置不出现生产锁路径（Rust readonly 不使用该字段） | `staging-r2/README-CUTOVER.md` |
| 同上 | 打包风险 1：配置错误要先连一次 9642 才暴露（`g2_live_shadow.rs` main 先起 9642 读线程再建 Sender） | **上线前小修轮（或换装前）Rust 必改**：先加载并校验 sender 配置再起任何 feed 连接，或加 `--check-sender-config` 只校验模式；在此之前换装依赖 DRY 全量复核，GO 失败一律手动回退、不自动重启 | 防止 feed 重连累积烧 IP |
| 同上 | 打包风险 2/3 | GO/ROLLBACK 期间必须暂停 Mac 侧巡检 cron（下一任应在换装**完成后**再挂 cron）；A/B 期间盯 load1 与监护日志（监护 load1>1.8 连续 3 样本会 TERM） | 同上 |
