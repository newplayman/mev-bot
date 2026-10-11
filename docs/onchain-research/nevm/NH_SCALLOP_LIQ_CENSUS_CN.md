# Scallop 清算初筛：两轮部分接受
冻结窗口：[2026-09-11T11:23:28.735Z,2026-10-11T11:23:28.735Z)。
high 发现真实 LiquidateEventV2，首轮单v1空页不能判协议零清算，原零结论已作废。
19包版本的typeOrigins包含v1与V2两类；V2定义origin为版本7地址。
观测956个事件/405 unique digest/23个event liquidator；top1=668/956=69.8745%，超过60%门槛9.8745个百分点。
接受的是观测子集初筛负向，不认定协议零收益；奖励USD与完整净额UNKNOWN。
38响应SHA/大小全部独立核，实际7测试OK，3真实digest的事件actor/principal/seized字段抽核。
两事件类型×30区间共60条cursor链均到尾；但相邻区间使用相同端点值afterCheckpoint/beforeCheckpoint，无重叠。
若字段均为排他边界，29个内部checkpoint会遗漏；现未证明含边界语义或补采这些边界，不接受完整窗口覆盖宣称。
完整总数/top1尚有边界缺口；956为已见下界，69.87%为已见份额，不冒充全链全窗份额。
deployed liquidate函数可见assert_whitelist_access调用；当前成员配置和是否实际限制开放调用UNKNOWN，不据调用名推白名单规模。
FixedPoint32价格字段存在，token decimals/奖励分配未核；principal/协议收入/抵押价值均不当bonus。
原交付source b346d4e6冻结ACCEPTED_PARTIAL_T105；T2_AUDIT_T105有SHA/3raw/独立计数。
按两轮规则封存，不第三轮；当前不进经济深挖。
重启条件：新完整30天窗口证明边界覆盖，事件>0、liquidator>=3、top1<60%；访问权限及经济随后验证。
