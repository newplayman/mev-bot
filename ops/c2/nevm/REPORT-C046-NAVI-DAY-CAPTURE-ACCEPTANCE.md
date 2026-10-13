[DONE] C046 NAVI单日已知sender采集验收；HF缺口继续同信封核验
时间：2026-10-13T16:52Z；agy medium14483/14630及U26D2784700已退出。
- 2026-10-12 5个已知sender包含前两大38/2及三位1笔并列者；并列名单非唯一top5，非全部参与者。
- U26D持续账本15对seq1..15成对及全部请求/响应SHA实核；本阶段新增6，累计15/600。
- ledger SHA 7d29acaa08cfeb09f5f2de900edaec5d70ac142d4dd4635676b1f03b9e0f5a64；min UTC reserve gap10.005509s。
- 5页各44/5/3/2/2笔，56唯一digest全部10/12 UTC；原始pageInfo均hasNextPage=false，已知sender筛选日内完整。
- 10笔明确FAILURE；严格exact package/module/function独立复算5笔含NAVI清算调用。
- 函数0x512f28261c1a293f49416d8885b8d5d32bde6dd68a99a0be36fe42b248e6833a::incentive_v3::liquidation_v2；成功交易同函数40次，支持归属。
- 这5笔是含清算MoveCall的失败PTB；错误发生是否到达该指令未查，不称5次链上清算函数执行失败。
- missingCommand=0仅本56条raw，非全网。其余5失败未见该exact调用，不把Oracle/Swap失败计入。
- HF延迟与全网failed总量UNKNOWN，不作0；不能由事件无HF推出历史对象不可用。
- 原client package substring/fallback不够严格；本次具体raw确实exact match，不晋升通用工具或重跑。
- 当前无后台NAVI collector；剩余HF对象历史路径≤8calls同账上限23，不延deadline，不新开线。
- 证据NAVI_DAY_CAPTURE/{raw_verified,C2_RECOUNT.json,numbers.json,RUN_OUTPUT}；父级验收0API。
