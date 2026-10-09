[DONE] R-019 / T-010 有限验证收口：PT被测退出路径为负，RLP费后净利仍证据不足，不进影子。
真实Morpho state override返回：PT取8.2343584847、偿还8.025886 USDC；同量USR单档报价0.655145 USDC，减偿还未扣gas已−7.370741 USDC。
RLP取14632.2231195、偿还18046.668096 USDC；同链卖出/解包、L2+L1费与日均可得净利unknown，不冒称全Morpho证伪。
已有源内筛出8个PT/RLP市场，符号分类与覆盖边界已注明；只1条luna-medium，其余Morpho子项停止。
累计96/150物理请求含错误目标16，90success/6error/0pending，Alchemy0；采集已停止，06Z首版提前交。

证据：[REPORT-T010.md](REPORT-T010.md)，原始清算返回均64字节，USDC虚拟账户余额/授权控制已验证；只override两片mapping叶子，真实市场、价格和赎回库存保留。PT兑换/报价为不同latest调用，未完整原子执行；旧错误目标返回0x排除。二级抽核两份raw及关键diff，未重复全套测试/验收循环。执行器提交`220e0169`已合并；raw/清单/用量hash见专项短报告。后续裁决交一级，不自动补采或转对象。
