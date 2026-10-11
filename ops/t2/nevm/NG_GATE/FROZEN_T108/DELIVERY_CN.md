# NG_GATE T100 修订交付

判定由 `ng_gate_t100.py` 根据 allowlist、已登记样本与原始响应计算。当前总判定：`GATE_INCOMPLETE`。
负结论可以接受，本次不把证据缺口粉饰成通过。

## 闸门结果

- 采样范围：既有 Suilend 40 笔、NAVI 40 笔 PTB 样本；新增 GraphQL 只查询 80 笔 checkpoint 和 80 个 checkpoint 前的官方 Pyth package/function 候选，不扩成全市场比例。
- 80/80 liquidation transaction 均取到 `effects.checkpoint.sequenceNumber`。GraphQL 每批 10 笔、最大响应 8 MiB、31 个请求；修订目录总量 524 KiB，目标卷剩余空间 607 GiB。
- 首次 HF<1 → liquidation checkpoint 延迟：`UNKNOWN`。历史 obligation/borrower 余额、当时抵押阈值/权重和事件时 oracle 输入未能在冻结 raw 里联结；当前 HF 不替代事件时 HF。
- 官方 Pyth 允许列表仅含官方 Sui 主网地址 `0x04e20d…0ad91`；官方文档记载 2026-08-26 升级。另见 package ID 的同名 `pyth::update_single_price_feed` 调用未通过该允许列表，保留为未归属。
- Suilend：直接 canonical package/module/function liquidation 7/40；同 tx 官方 Pyth update command 先于 liquidation 为 1/7，命令序样本 `DEGENERATE`（n=7，<20），不纳入总判；样本 PTB 内官方 Pyth updater sender 1 个；80个样本清算对应的最近官方 Pyth 前序候选 sender distinct 7 个（feed 未匹配）。唯一同 tx actor 对比为 1/1 MATCH。
- NAVI：直接 canonical package/module/function liquidation 6/40；同 tx 官方 Pyth-before-liquidation 为 0/6，`DEGENERATE`（n=6，<20），不纳入总判；样本 PTB 内官方 Pyth updater sender 0 个；最近官方 Pyth 前序候选 sender distinct 3 个（feed 未匹配）。`oracle_pro` update 共 118 个调用，不计为 Pyth；样本无可比 event actor。
- 其余直接 canonical liquidation call 未在 40+40 样本的 PTB 命令列表中确认：Suilend 33、NAVI 34；不把自定义 wrapper 或名字含 liquidat 的其他函数当作 canonical 命令。
- Feed ID 尚未与 liquidation 的具体债务/抵押资产匹配：实际 feed-gap 的 n、p50、p90、max、零 gap 占比均 `UNKNOWN`，没有填 0。CSV 另列「任意 feed 候选」checkpoint 差，只供排查，不能解释为目标 feed 延迟。
- 当前官方 package/function 的最近前序候选，在 40 笔 Suilend 样本上的候选 gap p50=858423.5、p90=5687755.8、max=6216461、零 gap=1/40；NAVI 为 p50=6172318、p90=6234826、max=6954878、零 gap=0/40。以上因 feed 未匹配，全部排除出闸门延迟判定。
- protocol-owned bot、price-source provider 和 updater sender 的协议身份均 `UNKNOWN/UNATTRIBUTED`；tx sender 数只表示该样本里发起对应官方 Pyth update PTB 的地址数。top actor 集中度不作为身份依据。
- 经济全 bonus/gas/net 与 `$50/day` 仍 `PENDING` NG1high/NG2high；没有 shadow 启动或交易执行。

## 文件与复核

- 逐笔表：`sui_gate_samples_t100.csv`；计算结果及 3 组请求/响应 SHA：`RESULT_T100.json`。
- T100 逐笔表不沿用旧函数后缀 matcher 的 `pyth_update_calls` / `pyth_before_liquidate` 汇总列；每笔根据精确 package/module/function 重新分类。
- 离线复算：`python3 tools/onchain_research/ng_gate_t100.py --data-dir /Volumes/My\ Passport/Local-Migrations/onchain-research-data/nevm/ng_gate/20261011T113015Z/revised_t100 --output-dir ops/t2/nevm/NG_GATE`。
- 测试：`python3 -m unittest tools.onchain_research.test_ng_gate_sui_gates tools.onchain_research.test_ng_gate_t100 -v`，7 tests OK。
- Pyth package registry: https://docs.pyth.network/price-feeds/core/contract-addresses/sui 。Suilend liquidation API: https://docs.suilend.fi/ecosystem/suilend-sdk-guide/suilend-sdk-api-reference 。NAVI official SDK liquidation/oracle methods: https://github.com/naviprotocol/navi-sdk/blob/main/document/accountManager.md 。
- 具体限制和 query/error 原文：外置目录 `.../revised_t100/`；首次无效 `Transaction.checkpoint` 探针已保留，实际字段改用 `Transaction.effects.checkpoint`。
- 前序更新 tx 的 `effects.events.nodes` 实测为空；PTB 中 accumulator/VAA 是纯字节输入，本次未实现其 feed ID 解码及资产映射，目标 feed gap 保持 `UNKNOWN`。
- 最近前序候选 tx sender 分别为 Suilend 7 个、NAVI 3 个 distinct；仅代表按官方 package/function 查询得到的最近候选交易，不说明它们更新了待清算资产的 feed。
- 复用 NG2 `000288` 时实际 request body SHA=`c3a286c138496531f7333f40be8f7be31c304cee3d9180252e9580034265c290`，manifest request SHA=`ca7aa407a163a6193a9266840100d83bcaf07d8ff79484c58f9bf35227128d83`，response SHA=`04f342f137c47138c165bd37e43413ca08dfe2347ffd040aac5b773513175070`；保留差异，不声称全部 raw manifest 均完整。
