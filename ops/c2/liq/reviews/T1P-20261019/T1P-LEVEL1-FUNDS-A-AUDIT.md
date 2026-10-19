# T1P 一级完整资金 A 审（发送端 r2 栈，最终冻结版）

- 出具：一级 T1P（Claude Opus 5.5），2026-10-19T00:1xZ
- 审查对象：readonly 冻结包 `g32s-20261018T225742Z`（tar `c36408aded4784b61e980bc11786cf9b13640c0682567676b2b045a0aaec9b4e`，bin `d63597ec43509f0cf1c53cc5043e6c7764da27bfca1e2190d992c2893e71b9e4`，r2 候选摘要 `3a38ba1edcc08ac74035cd24be5d759dc128fe1e64bed6ea55bd7f6a3dcfcb0e`，源码清单 `R39-SOURCE-MANIFEST.sha256` `72cc026a79ad0573af14b498a7b639a6757077b357870eeb4ae8c1705985197d`）
- 源码：`g2_sender.rs` `21f25e8e…`、`g2_stage_a_runtime.rs` `143b958a…`、`bin/g2_live_shadow.rs` `4c63b3cc…`、`python/g2_reconcile.py` `a7d5ef90…`
- 作者（代码）：二级执行器子代理（Rust FIX3/R3-8/R3-9、Python FIX3）；本审查人不是作者。

## 0. 裁定：**ACCEPT_WITH_FINDINGS**（BLOCKER 0）

资金主干闭合：唯一广播点、nonce 三方相等、费率 3×bf 上限、储备 5e12、单笔/日/总包络/余额地板/批次 20 笔上限、43 池白名单 + 逐候选路线闭包码哈希、签前模拟断言、停止与结算核对、钥与钱包锁、对账 UNKNOWN 不释放预留、readonly 隔离——12 条中 10 条 PASS、2 条需关注（经一级裁定后不阻断），0 FAIL。

## 1. 依据
1. 证据表 `reports/T1P-FUNDS-INVARIANTS.md`（只读审计子代理，逐条 file:line；被审 sha 核对一致）。
2. 一级独立复核（STATUS-T1P_CN.md 有原始结果）：
   - aarch64 二进制三次空目录独立重编逐字节一致（FIX3 `5e7d5715`、R3-8 `f735f890`、R3-9 `d63597ec`）；
   - amd-mi50 release 口径 lib+bins 242 过 / 2 败（仅既有 `g2_contract::t535_*`）/ 2 忽略；`g2_sender` 68/68；`source_scan` 2/2；
   - 影子 256 块对 R2-VERIFY-3 的 FIX2 运行 256/256、projection `5f889c29…`、decision digest `244f16c1…`、5/5 calldata 相同；
   - 交叉测试：Rust 写扩展账本 → Python b2 `load()` 严格重放 PASS；
   - Python 全量 103 过 / 0 败；b2 拷贝 36/36 未改。
3. 一级抽查（本次亲自读源码）：
   - `g2_sender.rs:42` `MIN_PROFIT_RESERVE_WEI = 5_000_000_000_000`（用户 10/18 批准 2e13→5e12）；
   - `g2_sender.rs:605-610`：签名费率上限 `min(prepared, 3×base)`，`prepared_max_fee_for_block = 3×bf(N)`；
   - `g2_sender.rs:607` `required_min_profit = gas_limit_with_margin(est)×fee + 5e12`，`:1503-1505` calldata minProfit 低于它即拒签；
   - `bin/g2_live_shadow.rs:1150-1151` calldata `minProfit = gas_cost + margin`；
   - `bin/g2_live_shadow.rs:526-553`（R3-8/R3-9）：候选 base fee 取头 N 自身；sender 模式缺失或健康线程未轮询过即 UNKNOWN。
4. 非作者独审：`W/reports/R2-REVIEW-3.md`（FIX2，0 BLOCKER）、`reports/R3-REVIEW-4.md`（FIX3+staging-r3，0 BLOCKER）、`reports/R3-REVIEW-5.md`（R3-8，含 §7 #5b：R3-9 与 #4 SF-1/SF-2 均关闭）。

## 2. 一级裁定
| 项 | 裁定 |
|---|---|
| 证据表 #7 minProfit 口径 | **采纳 calldata 口径 = gas_cost + margin**。理由：合约在实际利润 < minProfit 时回滚；签前要求 minProfit ≥ 1.3×节点估算×min(prepared,3bf) + 5e12，故成交笔净利 ≥ 5e12，回滚笔损失 ≤ worst_case = gas_limit×fee，并受单笔 1e14 / 日 5e14 / 总 2e15 / 批次 20 笔约束。引擎 `min_profit`（1e13）+ 边际是 stage-A 令牌的额外闸，不是 calldata 字段。 |
| 证据表 #9 钥副本 | NIT：`g2_sender.rs:797` `text` 字符串保留十六进制私钥副本未清零。进程内暴露，不改变资金闸；**下一次二进制修订时修**（与 R39-N-1 同轮）。 |
| #4 b2 Python 储备 2e13 | 仅 b2 自身 `send_once`/`readonly_preflight` 使用，g2 运行时不走；不生效，记录即可。 |
| #10 intent 父目录未 fsync | 崩溃丢 intent 时对账判 UNKNOWN 并停，不漏钱；记录即可。 |
| `extension_genesis.py` 不在 r2 摘要 | 由包 `SHA256SUMS` 与终审记录 `host_files` 绑定；记录即可。 |
| R39-N-1（独审 #5b）paused/basefee 读写顺序竞态 | 概率可忽略（仅首次健康轮询瞬间 + 节点恰好落后）；下一次二进制修订时修。 |

## 3. 未覆盖 / 上线前仍需
- runtime-config 原件（`beb54bd3…`）的字段由 DRY 在盒上逐项核；本审依赖 b2 `load_config` 硬约束推得。
- 链上合约（runtime `adc63869…`）minProfit 回滚语义未在本轮重验（10/16 smoke 已上链）。
- readonly 全路径 PASS 需在 g32s 换装后实测（R3-8 修复后首个白名单候选到达 would-sign）。
- live 配置、生产扩展账本 genesis、`chmod 700 /home/ubuntu/ohio_research`、用户新授权原文、终审记录均未生成。授权窗口 2026-10-21T19:38:20Z 截止。
- 本审不构成发送授权；真实发送只认用户本人的授权原文与亲手执行的命令。
