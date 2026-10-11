# C111 (d) 同梯队成本清单（草稿，2026-10-11T18:15Z，待并入 REPORT-C111）
目标能力（来自 C107r2）：在 Chainlink 喂价更新落链后 1–2 块（2–4 s）内把清算 tx 送进 Base 定序器；出价中位 ≈$0.07/笔，不是门槛；闪电贷可替代本金。

| 项 | 方案 | 月费 | 依据 / 置信 |
|---|---|---|---|
| 信号 | 订阅 Morpho 市场对应 Chainlink 聚合器的 AnswerUpdated / NewTransmission（链上），可选 flashblocks（200 ms 子块，预确认） | 见 RPC 行 | Base 文档：原始 flashblocks WS `wss://mainnet.flashblocks.base.org/ws` 供节点运营者用、每 IP 限 10 连接，**应用应走支持 flashblocks 的 RPC 提供商**（pending 标签 / eth_subscribe）。 |
| RPC | 付费 Base RPC（含 flashblocks 订阅）；Alchemy PAYG $0.45 / 百万 CU（300M 以内） | 估 $50–150 | Alchemy 官方定价页；第三方称 2026 W38 起改为统一 $0.525 / 百万 CU，**未经官方确认**。用量 UNKNOWN（取决于订阅 + 每块状态读取频率），区间为估计。key2 免费档 getLogs 只许 10 块，不够实盘用。 |
| 机器 | 1 台靠近 Base 定序器的云主机（区域 UNKNOWN，候选 us-east） | 估 $30–80 | 估计；可复用现有 AWS 账户。定序器位置未公开 → 延迟需实测。 |
| 执行 | 闪电贷清算合约（Morpho Blue 自带 flashLoan / onLiquidate 回调）+ 抵押品换汇路由 + 发送端 | 部署 gas < $5 | 合约与发送端属于真钱代码：按协议交 codex，需用户另行授权并走 live-trading-gate。 |
| 每笔成本 | 优先费 + L1 费中位 $0.06–0.08；败者 revert 中位 $0.06 | 随笔数 | C107 原始收据实测。 |
| 工程量 | 状态跟踪 / HF 计算 3–4 人日（可复用 GA1/GA4、C108 代码）+ 合约与测试 3–5 + 发送端与监控 2–3 + 影子 / 零值验证 2 | 合计约 10–14 人日 | 估计。 |

- 固定月费合计估 $80–230（比 C107 写的 $230 更宽，均为估计，需报价确认）。
- 未知项：定序器地理位置与我方实际送达延迟；flashblocks 是否真能比链上事件早 1 块；换汇滑点（大额抵押品）。
