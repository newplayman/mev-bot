# N015-QTUM 部分交付

- 硬截止为 2026-10-11T03:06:58.363151Z；01:45Z 是一级授权通知时间。冻结起点 02:22:06Z，截至最后探测 03:06:19Z，已记录44分13秒观察跨度；截止前不足一小时，只能交raw-only结果。
- 19 次 manifest GET：4 份官方 schema HTTP 200；15 次主/测试网 API (latest/info/recent-blocks) 均 status null、TLS/连接失败。另一次 curl recent-blocks exit35。错误只限定这些调用，不外推链上机会。
- Qtum 官方开发者页指向 qtum.info API；blocks.qtum.org 仍是 skeleton/health check。API 主网/测试网路由、分页上限100、块/交易/合约/QRC20 schema 可核；无任何当期链上交易 raw 响应。
- 实际样本 0（至少3目标未达到）；verified swaps=0、gross同owner闭环=0只是证据计数，不表示全网为0。分母/概率/窗口完整性 UNKNOWN。
- prevout fee、gas/payer/refund/失败费、控制脚本/OP_SENDER/token owner、QRC20 decimals、pool attribution、dust、奖励分类、净经济与覆盖全部 UNKNOWN；候选 UNKNOWN。
- 负结论可接受。未使用私有key/付费/钱包节点RPC/签名/广播/桥；无合成交易或模拟回执。
- 公共 raw 和12请求 manifest: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/QTUM/20261011T022157Z/`；manifest SHA256 在 RESULT.json。
- 来源： https://docs.qtum.site/ ; https://github.com/qtumproject/qtum/ ; https://qtum.info/ ; https://github.com/qtumproject/qtuminfo-api 。

- 公式：native fee = 已证 prevout 输入总值 − 输出总值；同owner同资产 gross 闭环须同时证明 A gross out 与 A gross back，且盘点中间库存/dust；net = gross proceeds − cost − success fees/tips − same-actor failed fees − execution costs；本轮均 UNKNOWN，日化不算。
- 最终验证命令输出：`python3 -m py_compile tools/onchain_research/n015_qtum_probe.py` exit 0；RESULT/PROPOSED_ROW/manifest `python3 -m json.tool` exit 0；manifest GET=19，schema HTTP 200=4，API=14、status present=0，cache=55005 bytes，report=17 lines。
- manifest SHA256 `d9a4b4cfb947d1aa0e21112693d5efd9c57667245750fd0f290a17152fd52fcf`；raw SHA256 map见 RESULT.json。源码/接口来源URLs见 RESULT.json。commitSHA（证据内容提交）：`30402c2b02c126b09d805987fa8a7fde98953d5e`；提交后 `git status --short --branch`：`## nevm/n015-qtum`（clean）。
