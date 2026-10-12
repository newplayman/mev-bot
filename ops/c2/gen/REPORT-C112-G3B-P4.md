# G3b 与 P4 验收（c2-gen 2026-10-12）
## G3b 按规模报价缓存（Haiku xhigh；ACCEPT，合入 fcf75916）
- position_pricer_b：观察名单（HF<1.05）→ G3a repaid/seized → QuoteProducer 1×/2× 按规模报价 → 四字段缓存；reprice() 纯函数无网络（线性缩放报价）。144 次 RPC（mainnet.base.org 1 rps，0 错误）。测试 research.test_position_pricer_a/b 30/30、research.test_research 全过（须在 tools/base_liq 下以包路径运行）。
- 生成器改动（opportunity_generator.py:179）：注册表 oracle_type=null 原被当 "none" 全过滤；现按未知处理——S0 可用、S1 仍关。
- **实况**：当前 HF<1.05 的 5 个头寸全是尘埃/坏账（抵押 1–1.1e11 raw），唯一可报价的 USDC 头寸报价为 0 → 真实数据下 0 模板是**正确**的，不是链路缺陷。正例测试用 G2 真实市场级报价。
- 限制：非 USDC 借款币的 loan→USDC 换算路径未实测；reprice 为线性近似。
## P4 10/08 定时回放（agy flash-high；有界接受）
- $ 加权前 40 个事件（毛利 $23,314），按原始间隔定时回放（加速 k=600），40 条本可发送签名（测试 key，broadcast=false）。
- 落位差：我方先到 1、同 flashblock 16、落后 23（Δ=−1 22 笔）；我方出价 min(10%,$1.50) ≥ 对手实际优先费仅 8/40；**估计可赢 5/40、毛利 $582（样本 2.5%）**。首单示例：对手优先费 $815 vs 我方 $1.50。
- 偏差：est_profit 用 C107 毛额 + 单一报价率（全程仅 13 次 RPC），**未按规格用 G3a + 历史按规模报价**；flashblock 边界按 tx_index/总数代理估算。排队延迟（p50 10 ms）是加速 600 倍下的值，参考意义有限。
- 含义：崩盘波里对手出价远超 $1.50 上限，S1 当前参数在崩盘日几乎拿不到份额——与顾问"崩盘日高出价档关闭、S1 先跑非崩盘"一致；S1 的收益要看平静日。
证据：DATA/gen/c2/c112/p4/out/、ops/c2/gen/p4/
