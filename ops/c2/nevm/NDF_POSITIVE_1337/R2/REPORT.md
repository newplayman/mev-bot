[DONE] ND-F正样本两轮最终部分验收；不第三轮，我方收益与零库存UNKNOWN
核验时间：2026-10-13T14:17:55Z；high79267/79687退出，medium因果质量失败一次后升档；非断线回退。
- 原输入双SHA与源码SHA43dcdc96…均匹配父级原读；verify.py实际复跑exit0，缺源码不会跳过后宣称PASS。
- 48435936块时间13:36:17Z；Core book13:36:18.347Z，两者时间偏差1.347s。
- prequote age753.143ms在Core返回后、DEX报价前计算；publish时年龄80730.307ms，不能用stalefalse证明发布新鲜。
- 原码固定slot0/Quoter hex(block)，代码传参链已核；实际raw eth_call payload pin仍UNKNOWN。
- high误写0x2e30bc0（对应48434112），父级纠正预期tag为0x2e312e0；不因代码意图宣称wire已核。
- 撤销medium“旧Core配新DEX制造假价差”推理；仅时间对齐/代码pin意图不证明历史两腿同时可执行。
- 2.465787203base→DEX201.124907quote；Core实际cost200.594254716、毛差0.530652284quote。
- 参考Core费7bps=0.140415978quote；Quoter已含fee500/价格影响；成功gas估计0.000809034quote。
- 算术名义差0.389427272quote=19.413680237bps已复算，不是美元、实际成交或我方可达下限。
- 同轮200/300深度不是两个事件；前后四测负不作路线证伪；burst在数据陈旧时未完成重测，continuity UNKNOWN。
- 三问：研究固定增量年成本0；场景Core预置cost+参考费200.734670694quote。
- 场景EVM预置base2.465787203及该笔gas97638×102045666/1e18=0.000009963535HYPE；无据0.01备付推荐删除。
- 场景非实证所需库存或资金授权；闪贷免Core本金/跨域共同回滚能力UNKNOWN，我方净区间UNKNOWN。
- 全链成本vs全部策略年均收益尚无已证关停依据，N-D仅只读继续、10/19窗口不提前裁决。
- 证据NDF_POSITIVE_1337/R2/{numbers,verify,c2_rerun,REPORT.high.original}与c2_source_excerpt；本轮新增RPC0。
- 下一项：离线日报补publish-age分母与正测量诊断（新任务，非第三轮raw pin）；不改在跑采集器。
