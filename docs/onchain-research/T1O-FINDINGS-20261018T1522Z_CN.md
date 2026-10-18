# T1O 接手后三条纠偏（2026-10-18T15:22Z，一级实测）

> 对账：T1N 交接 §2 全部吻合（影子 1452437 / bin 7d6e6a9d…、日志器 1452919、Base S0 3696337、9642/8548 各 1、账本 11 行 b1a09072…、nonce 0x140、余额 0x662bf7e34871b、磁盘 56%）。巡检 cron 已重挂（本会话 8b892337）。

> **更正（15:5xZ，顾问挑刺后）**：下面"全部高于 3.3e13"是把地板当常数的错误比较。地板逐候选 = `1.3×estimateGas×min(prepared_max,3×bf)+储备`；6667 bps 下边缘候选 minProfit≈3×费、地板≈3.75×费+储备。顾问用 24h 数据逐笔重算：过地板 62/94（储备 2e13）→ **83/94（5e12）**。所以降储备是**小解锁项**（不是无关）；大卡点仍是白名单（4/15）。另：`prepared_max` 两端须对齐 Python `record_inputs.py:189` 的 3×bf（已写入规格 R11）。原文见 `ops/c2/liq/reviews/FABLE-CHALLENGE-FIRST-ROUND-20261018/ROUTE-RUST-HOTPATH.md` 补充 4。

## 纠偏 1（原文，结论已被上方更正部分推翻）：生产参数下费用地板不卡人；卡人的是 R9.1 白名单

- 生产影子（g31f/g31g/g31h）都带 `--safety-margin-bps 6667 --min-profit-wei 1e13`（实盘机 `/proc/1452437/cmdline` 实读）。链上 minProfit = gas + 毛利×0.6667。
- 当前参数下 15 个 would-send 的链上 minProfit **最小 5.56e13，全部高于旧地板 3.3e13**。T1N §5 表里的 3.2e13 / 2.4e13 等来自 Rust 重放夹具（引擎 minProfit = REVM gas + 10%），**不是生产参数**。降储备 2e13→5e12 无害但不是解锁项。
- 15 个 would-send 按 R9.1（纯 V3 + 43 池 + 9 代币）分类：**4 个可放行**（91570989、91610140、91656782、91789740），8 个含 V2 腿，3 个池不在 43 池内。约 9 小时 4 个 ≈ 每天 10 个合格候选。历史全量 237 个里 93 个合格（39%）。
- 原始数据：实盘机 `g31{e,f,g,h}-*/runs/*/nodestate-events.jsonl` 中 `outcome==NODESTATE_WOULD_SEND`，`discovery.legs[].venue/pool/token_*`；白名单取自 `USER-AUTH-R9.1.txt`（sha256 2fe2ce84…）。

## 纠偏 2：R9.1 前置 1 钉死了候选通道二进制，Rust 路线需要用户新原文

- R9.1 前置 1：「实时候选通道为影子包 g31f——与 v3.1e 同一二进制（sha256 8b4ee027…）」。
- 现跑 g31h（7d6e6a9d…）≠ 8b4ee027…；Rust 发送端是 `g2-live-shadow --mode sender`，同进程、新二进制，**按原文字面无法满足前置 1**。`ops/c2/liq/reviews/` 里也没有 g31g/g31h 换装批准记录。
- R2 窗口 2026-10-21T19:38:20Z 截止、不可延长。
- 结论：Rust 路线上线前需要用户本人出新原文（一级不能起草，分类器拦）。一级可提供"相对 R9.1 需要变的事实清单"。

## 纠偏 3：Rust 发送端把两道 R9.1 要求"每笔签前"的检查挪到了租约

| R9.1 原文 | Rust 现状（`g2_sender.rs`） |
|---|---|
| 前置 4：「每笔签前现取链上 latest nonce、pending nonce，仅 latest=pending=扩展账本 next_nonce 才可继续」 | 只在租约签发时由 Python 核（`Lease.start_nonce`），节点批 A/B 里没有 `eth_getTransactionCount` |
| 白名单段：「55 个代码哈希…每笔签前由 eth_getCode 计算 keccak256 与审定登记值严格比对」；(a)：「EIP-1967 代理另以 eth_getStorageAt 比对实现槽」 | 每笔只核路线上的池（`check_pool_codes`）；代币与实现槽只随租约（`assets_ok`） |
| 扩展账本段：「按最终审定 sender 的状态机记录 reserve/signed/submit/settled/unknown/stop…不得另建空账本」 | Rust 写自己的 `ledger_path` 账本，与 `rh-arb-extension-ledger/v1` 不是同一文件 |

## 附：Rust 发送端基于 g31g 源码，未含 g31h 提速

- 三方合并（基 g31g、我方 Rust 发送端、对方 g31h）：`g2_live.rs` 干净合并；`g2_live_shadow.rs` 仅 1 处冲突，是文件末尾两边各加的 `#[cfg(test)] mod`（两个都留即可）；`replay.rs` 测试夹具两边各有版本需对齐。生产代码无语义冲突。
- `source_scan` 基线失败的实际命中：`m4_g1_trigger_prefix.rs:421/461` 的 JSON 键 `"wallet_key_access"`、`g2_live.rs` 测试里的负面方法清单，都是误报；加上 `g2_sender.rs:369` 的真发送。
