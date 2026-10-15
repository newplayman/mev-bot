[ESCALATE] T148 预算trace两轮PARTIAL收口；冻结钱码路由前引用未赋值send_block已局部真实源码复现。

2026-10-15T02:06:56.342246+00:00。high36323实际02:05:11Z exit0，但agy日志print timeout6min，TRACE/RESULT/probe/原始测试不存在；不是网络断线，不作第三同spec。计数上界仍UNKNOWN，24预算不动。
- 根29行以内小核：从b158的原AST抽取3365 if self.s1_live(route try)与3379原赋值，保留函数局部作用域，实际执行得到SenderError，cause=UnboundLocalError；事件error_type同，路由/RPC/sign/send计数0。只证明精确源码片段，不声称完整_submit或生产输入PASS。
- 证据/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-send-block-root-repro-o_0arxoc/REPRO.json及EXTRACTED.py；sender完整SHAb158e9f0e282a3bfd9ecc07b2ed72ebf6b3c1f9cc4bfc8beaca551f61690bef4未改。
- 建议真钱窄修：将现3379 send_block=int(self.cache.get("block_number",signal_block))赋值前移到路由if之前，移除原行(净+1/-1)；保原缓存/后续独立头/fee/祖先/年龄/STOP/余额/费用闸。不加RPC、不绕闸。送钱路径只交原luna，待一级确认这项scope再实际派；其余保持冻结。
- 静态引用风险与构造缺真crashstate是两个独立阻断；修赋值不代表输入恢复、预算成立或四验通过。
- 本轮真实RPC0/R5最后209/300余91，新机observer209868停；无新私钥、签名、广播、生产恢复。
- 继续不依赖钱码裁决的observer catchup head读取节奏源证据/离线producer反例（agy medium单槽）；head全成本设计审过后仍须另请用户付费试跑批准。
