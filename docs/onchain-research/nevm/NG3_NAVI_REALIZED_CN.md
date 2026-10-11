# NAVI balanceChanges 复核：部分接受，净利润仍未知
冻结2242events/2236tx，30天窗[2026-09-11T09:42:25Z,2026-10-11T09:42:25Z)。
224公共GraphQL真实响应SHA/bytes独立核；2236tx有effects+余额/PTB；3一级线索真实digest/recipient/SUI字段已复核。
口径：每tx sender+positive非sender recipients再计全币正负delta；distinct sponsor排除；sender桶非同人控制证明。
实际protocol address名单未核，所有正收款仍暂留并flag：用户要求的非协议排除尚未完成，不接受最终实体净利。
已知币余额变动按缓存价折算subtotal72282.02USD，不能把未定价币补0，更不能把subtotal叫全窗利润。
10/08 UTC subtotal49180.49USD；剔除此24h后，剩余29天时长的subtotal均值796.60USD/day。
UTC完整自然日排除10/08及两部分边缘日：28天均值823.47、中位0.91USD；不能冒充29个完整自然日中位。
原worker去10/08锚定bin的29bin均值798.50/中位2.75，属09:42:25锚定口径，不等UTC10/08剔除，原数字仅归档。
原30天去top3 subtotal211.53/day，是现金流mark情景，不是完整实现净利，不能据此过50/day闸门。
metadata显示SUI余额decimals9，事件缓存换算8；余额必须按9，事件可能为协议内部尺度，不能仅此差异断言bonus参数计算必错。
历史mark不是逐笔tick：所选quote误差中位5.90h/max21.64h；部分币metadata/价格仍UNKNOWN，币库存/来源/flashfee未齐。
balanceChanges已用owner净变化，gas不再扣第二次；2236gasOwner余额均可核，2034接近纯gas，202含其它SUI流。
6h87… sender-579.260897068 SUI、recipient+7316.251223410；5hb4… sender-145.924627336、recipient+500.804511226SUI/+1815.758115USDC；2vMdp… sender+1356.357037390SUI。
不能把旧mark13377/8067/7113当实现利润；参数情景10647/day标签撤回，NAVI仍UNDETERMINED，5/10%可达净额UNKNOWN，不启动影子。
sender桶known cashflow top1约31%，不是已实现利润或控制实体份额。
Gas独立追加：10/08 111tx中位138.88×RGP、>=5×54.05%；其他2125tx中位1.01×、>=5×9.18%，见NG_GAS_PRICE_CN。
未交独立NG3测试套件；本线真实raw/CSV/3样例复核，不宣称tests PASS。Gas7tests实跑通过。
原source1d214733，归档ACCEPTED_PARTIAL_T107，transactions.csv外置路径/bytes/SHA见TRANSACTIONS_REFERENCE。
本轮接受余额原始证据/已知subtotal和缺口；不再无限模型复审。经济门槛尚不能裁决放弃或推进。
