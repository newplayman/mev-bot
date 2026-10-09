# SPEC L1：wsNET 定时清算器（RH，Morpho Blue）

## 目标
用最小成本在 RH 上拿到真实正收益：在预言机跳变（或漂移）使 wsNET/USDG（及 PONS）仓位刚变得可清算的那一刻，争取排进区块首位完成清算。
**时间窗口有限**：NET 正在衰退（T8 §5），以最快速度到"用户可启动的小额实盘"为准，不追求完美。

## 必读证据（只读结论章节）
- `T8_RH_WSNET_LIQ_DEEPDIVE_CN.md` §0、§1（机制与地址）、§2、§4、§7（实盘需求）、§9（风险）
- `T5_MORPHO_LIQ_NEWCHAINS_CN.md` §2（市场与预言机）
- 可复用代码：`tools/onchain_research/t8_*.py`（`t8_shadow.py` 的预测逻辑、extSloads 批量读）、`t5_latency.py`（判断仓位是否可清算的谓词）
- 影子数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/`（predictions.jsonl、events.jsonl）

## A. 合约 `contracts/LiqWsNet.sol`（foundry）
1. 由 owner 调用 `liquidate(批量: marketParams, borrower, seizedAssets|repaidShares, minProfitUSDG)`。
   - **入口先便宜地早退出**：用 try/catch 读预言机 `price()`，失败就返回；再读仓位，健康就返回。目标是早退出路径 gas ≤50k。
   - 批内某个借款人失败不影响其他借款人。
2. 在 `onMorphoLiquidate` 回调里完成：wsNET → sNET → NET 的解包（在 fork 上实测确认这些步骤是同笔即时完成的）→ 在 V2 对与 v4 池之间分拆卖出 NET → 授权 Morpho 拉取 USDG → 检查利润 ≥ minProfit，否则 revert。**全程不需要自有资金。**
3. 只有 owner 能调用，并提供 `sweep(token)`。不可升级；不保留任何外部任意调用入口。
4. 只清算已经真正可清算的仓位（Morpho 本身也会校验），不做任何预言机或池价操纵。
5. 测试：
   - 单元测试；
   - 在 RH fork（anvil，`--fork-url` 指向 Pocket 归档，fork 在历史区块）上复现 ≥5 笔历史 wsNET 清算，产出要与在位者实际到手值对照，误差写进报告；
   - 早退出路径的 gas 实测。

## B. 定时发送器 `bot/liq_wsnet/`（Python asyncio 或 Rust，由二级决定；部署在 Ohio 机，2 vCPU aarch64）
1. 预测：复用 `t8_shadow.py` 的逻辑，持续算出每个仓位的 S0（= lastObs + 1800）和漂移型 T*，以及届时可清算的仓位集合与金额。
2. 时钟与区块节拍：Ohio 机用 chrony 对时；轮询 `eth_getBlockByNumber latest`（离 RPC 约 2 ms），学习"墙钟秒 → 首块产生"的偏移。10/15 解封后可以改用 feed，但同一 IP 最多 2 条连接。
3. 尝试策略（参数化，实盘校准，依据 T8 §7）：
   - 跳变事件：1 笔走 BlockRazor（免费档每 5 s 只能 1 笔），2–3 笔走官方 RPC，按 T*+δ 错峰发出；
   - 漂移事件：在预测的 ±2–5 s 窗口内每个区块发 1 笔，全部依靠合约的早退出控制成本。
   - 交易提前签好，多个 EOA 轮换，避免 nonce 串行。
4. 安全闸：
   - 每日 gas 预算上限（默认 $2）；
   - 连续失败 N 次自动停机；
   - 存在 `LIVE_STOP` 文件即停；
   - 每个事件最多尝试 K 次；
   - 私钥只通过启动参数传入文件路径，日志中绝不出现私钥；
   - `--dry-run` 模式：只签名（用一次性测试私钥），不广播，并在事后用 eth_call 模拟结果。
5. 日志：每个事件记录预测 T*、发送时刻（ns）、RPC 返回、上链区块和 tx_index、成败及原因，以及在位者赢家（用于对账）。

## C. 验收（交一级前必须全部满足）
1. 合约 fork 测试全部通过（贴输出）；≥5 笔历史复现的误差有说明。
2. 发送器 `--dry-run` 在 Ohio 机上连续跑 ≥6 小时：覆盖 ≥3 次真实事件，给出"假如发送"的时间线与 T* 预测误差，零私钥泄露，零真实广播。
3. **待用户执行**的一行命令清单，每条都先在零发送模式下彩排过：
   - 部署合约；
   - 给 EOA 充 gas（建议首批总计约 $20 等值 ETH）；
   - 启动实盘（初始 K 小、gas 上限小）。
4. 首日实盘后的对账脚本：成功和失败笔数、gas、净利、tx_index 分布、输给了谁。

## 执行器建议（由二级最终决定）
- 合约、回调和资金路径：codex 子代理 `gpt-6-luna` high。涉及资金安全，不交给 agy。
- 预测与日志脚本、fork 测试样板：agy flash。
- 发送器的时序与安全闸：luna medium。
