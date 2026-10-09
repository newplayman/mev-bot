[BLOCKED] G-002 初稿未通过验收；同级修正进行中。
- SHA bbdeeba10b05094d7cbe71a2b38cd73bbfbc23e2 存在，worker git status为空。
- 抽查报告、gen_g002_follow_money.py:130及tests：选最大USDG正流入者并直接称净利，未闭合跨地址出资/其他代币/native负债。
- gas USD使用固定ETH价；该值不能称逐笔历史已实现净利。
- 48笔清算样本/18收款实体被称全链Top20，末两行用金库库存/探测补位。
- 本次不认可$16,929.58已实现净利、不认可所有bounty证伪。
- 原始48交易/61事件数据保留，可用作限定样本资金流研究。
- 修正：wt-gen-g002-fix，agy flash；规格G002/FIX_SPEC.md，日志G002/agy-fix1.log。
- 测试未复跑；待会计边界与代码修正后抽验2项。
- 待批事项无；禁止删除/交易/节点操作保持。
