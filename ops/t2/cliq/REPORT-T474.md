[ESCALATE] T474 T470历史模拟数据组件收，工具R2在途；T471离线桥接组件收，生产NOT_READY

UTC 2026-10-16T11:52:54.955718+00:00。原件 `ops/c2/liq/t474-bridge-components-intake-20261016T115254Z/ROOT-CHECK.json`。

- T470原43清单全SHA同，18组request/response SHA与id全同，102407B；N末态getCode两条均14231B/adc63869，from固定owner，2 eth_call均0x无error；2 simulate status=1、真实合约emitter/ArbExecutedN：4腿毛利44511882644931 wei/gas684087，2腿17050417296710/gas378301。仅历史模拟成功，未扣本方完整发送费用，不计实收/日收益。
- 两条调用实际使用final保护minProfit(21711660504873/11082699999671)，不是所要求的minProfit=1；原报告表内源码/账本/output SHA也与当前MANIFEST值不符，清单自身43/43一致。数据事实保留，不把错误报告当通过。
- 工具准入未收：缺hash/长度仍可RPC；缺result/非空返回及非EVM错误分类不严；resp.read无界、最终output用w可覆盖。已派唯一agy同档R2 T473修新路径并补反例，旧raw/旧代码不改，新增自家RPC≤12使原18+新增≤30，0签发。
- 根抽跑原负例2项PASS(错hash/缺code均拒)，不冒称全套重跑。
- T471新92项清单0差；原16测试exit0日志已核，根抽跑真实两条重建测试1项PASS。frozen_bridge d8566d32与T470同字节，2/2最终hash/长度一致；final/cd0分开，sender拒过期/N+8，未静默改为N+1。
- T471暂以native25c5/early19a1为基线；SMOKE_FINAL_NATIVE_REBASE_PENDING。待T468最终版再窄rebase后完整A审一次。此轮不启动生产、不交用户批量原文。
- SMOKE作者已消费本线补充的真实T464 33组RPC位置事实，正在续做回放并修其父级发现的nonce重载判断；当前仍移动候选，不派独审。
