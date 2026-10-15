[DONE] T149：7day R2 仅部分接受文档准备；本勘误优先于原三份文档的冲突表述，不是采集启动令或结果。
原件目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-seven-day-spec-only-r2-20261015T091504Z/evidence-20261015T091504Z。
原件 SHA 与核对结果：ROOT-T149-DELIVERY-VERIFICATION-20261015.json；保留原件，不覆盖重建。
1. 日块数按真实 header 计：基准区间 88072745..88930070 共 857326 块；原“每日8.64万–14.4万块”错误。144000 若使用，仅是待实施的 logical RPC 帽，不能截断一天的块覆盖。
2. 基准日首尾精确相差86400秒尚未由本批核证，不当事实。各日使用半开时间窗 [T,T+86400)，start 为首个 timestamp≥T 的块且前块<T；end 为下一日 start−1，不要求某块 timestamp 恰好等于目标。
3. 同地址闭环必须仅一币净正、其他币净额=0；多币净正、库存外移、池/PoolManager/零地址不得混入。原生 ETH 缺 trace 则 UNKNOWN。
4. Top1% 明确沿既有表 floor(N×0.01)：3348→33、33893→338；另报截断公式和人口，不把它混称 ceil 或写死33。
5. 未知数值/布尔指标允许 null 并给原因。原 schema 多处 number/integer/boolean 不允许 null，故仅作为字段清单，未经适配不得作完整结果验证器；JSON可解析≠JSON Schema语义验过。
6. 净额必须用逐笔 receipt 的 gasUsed×effectiveGasPrice（L1已含，不重复加）及同块价格证据扣费。缺 gas/价格则 net=null；“gas极小忽略”只能另报毛额，不算净额。
7. /data2/t1-census-final-20261015T081214Z 是派生分析目录，不独自证明 raw 全覆盖。真实 Swap 索引为 /data2/liq-rh-census-capture-20261015T041426Z/run/census_ledger.db，Transfer 为 /data2/liq-rh-transfer-carry-20261015T064702Z/collector-ledger.db；须沿请求/响应 SHA 追原件。
8. 工作器项目测试 socket 拦截继续保留；不得把 Mac 的 socketguard 路径全局注入已授权家庭 RPC 采集器或 AGY 控制面。真实采集须明确家庭端点白名单、预算、原件落盘，0官方/中继 feed。
9. 用户已授权按天研究，root 在完成入口审查后可在既有范围亲起，无须凭空增加用户重批；本批没有 collector 实现或运行。单日≤5rps、新/data2、nice10、≤4GiB、oom1000、磁盘85%停，先核上一日完整性，不自动连跑7天。
10. n<10 标注精度退化，不把覆盖完整的零事件日从7天分母删掉；partial/UNKNOWN独列，不能外推成已完成7天。
11. 495条去Morpho及明确固定奖励的优先输入，不等于一级下限502；复杂间接地址名单缺失时不得猜。历史毛额与校准比例不直接写入真钱信封或生产闸。
后续仅在慢速关键路径不受挤占时实施采集入口；本批不另起第三轮泛审，不宣称7天终表完成。
