[BLOCKED] L2 agy第二次交付仍无法支持净利验收；按两次失败升级luna-high。

- bc82d144实际存在且clean，原日志9passed，父抽selector/gap两测试2PASS。
- 已修selector/代币decimals/只读CLI/缺块/容量截止，静态修复可采信。
- 但WETH仍在缺gasPrice时硬扣0.000008ETH并判正；USDG fallback gas/peg无实际来源，CLI无价格注入，netUSD始终UNKNOWN而正信号来自gross。
- 缺成本不能把gross正当可执行净利；后续48h必须接实际gasPrice/估值来源，分别模型与未知。
- 冻结review T001/l2-smoke-REPORT.md；原报告l2-attempt2-RAW-REPORT.md；实际RPC计数0，未部署。
- 失败1证据REPORT-T001-L2-REJECT.md/首次日志；失败2证据本报告+review+T001/l2-shadow-agy-fix.log。
- l2-shadow-LUNA-SPEC.md已写，允许升级luna-high，不用sol；L1继续优先。
