[DONE] R2-CAPTURE-ADMISSION 第二轮部分接受；真实成交/收益/节点裁决仍 UNKNOWN，不再第三轮返修同工具。

- 实际源码 commit `993c5458`；三级报告写 `87956539` 不符，以 git log 为准。工作树仅任务输入未跟踪，不将报告自报 SHA 当证据。
- c2 独立完整回归实际 51 PASS、exit 0，外置原日志 `codex-t2/c2liq/rh-r2-capture-admission-high-20261014/c2-independent-tests.log`。测试通过仅证明列举用例。
- 已证并部分接受：禁止 raw receipt 兜底确认；reorg 永久隔离；默认无完整窗口证据不外推；未知费用不再假造 $0.05；缺 activation epoch 预算不标 compliant；严格 USD 日 3/48h 6 的离线审计分支。这里只存证，不生产合入。
- c2 新反例再现（同目录 `c2-native-loss-recheck.json`）：独立 canonical receipt + USDC 100→101.5 + native 80→0，仍 ADMITTED/CONFIRMED/fill=true/real_closed_loop_fills=1；仅报 gross1.5/net−2.5，遗漏 80 ETH。不能称完整闭环，更不能计经济捕获。
- 源码 `bundle.balances` 只载入未实际使用；无独立余额时 `balance_reconciled=True`。价格和 minProfit/借款容量仍容许 raw 自报。canonical map 内 tx_hash 缺失亦不能据此称严格独立认证。
- 当前 r 是笔数 fill/count，不是美元捕获率；没有金额分层或独立可执行价值权重，不能直接乘两腿日美元额。窗口 metadata 布尔声明亦不代替覆盖证据。
- 两轮后依 PROTOCOL §5 收口：已证保留，原 spec 中“完整 token/native / 独立余额 / 可达日净与 KEEP”不接受。capture 输出必须视为诊断候选，不能送入真实风控或节点留关决策。
- 03:30Z 五项整体尚未就绪；真实运行生产者、canonical 成交/每日现金桥证据、美元捕获与双臂归因未接线。由 V2 接线任务继续提供真实来源；不把该未完成模块换名做第三轮返修。
- 未访问 RPC/WS/keys、未交易/部署/启停。C036 与家庭节点抽样维持只读待命，未借本任务重启。
