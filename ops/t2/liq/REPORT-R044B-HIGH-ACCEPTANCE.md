[BLOCKED] R044B flash-high交付9e22a586实际验收FAIL；不能用于影子命中/漏报/净利统计，未合入。
三级9项unit tests根实际复跑全过，但针对合同的独立反例发现阻断：
B1 相同池反向token/方向仍matched=True、TP_CAPTURED_BY_COMPETITOR；实现只比set(pools)，不是同环路证明。
B2 无token流/amount证据的两笔不同池Swap仍被判closed_loop；zfo硬写True，tokens空，普通多跳会误报套利。
B3 原始JSONRPC block.number='0x64'抛ValueError；raw receipt gas/idx同类问题，实际链上数据无法直接输入。
B4 两腿缺token填虚构0x1/0x2、方向写死、recv当detect；tri字段未核engine真实schema；正净利反推state完整不成立。
B5 匹配分支先TP后税/state/gas；反向普查不查缺状态/hook在watchlist，缺coverage可输出召回指标，分母不可靠。
B6 只有采集计划；gate-url参数未执行网络采集，没有collector。净资产delta用UNKNOWN:0占位，不是真实净流。
根命令：PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -q tests.test_r044_match_analysis（9 passed），随后三反例实际输出已落盘。
这次是实际交付不可用，计flash-high失败1；medium plan-only仍属spec问题不计。
按阶梯v2派codex gpt-6-luna medium第1次，独立分支liq/r044-analysis-b-luna base9e22a586；修复脚本/真实schema/collector/coverage并新增有效E2E。
执行PID20307，独立PID守护20308，实际ps核活；原准备deadline16:04:35Z保持，不增预算。A原flash-high资源版继续。
当前无最终研究结果；未启动冒烟/2h；只允许fake/已有归档，长采集根安全审后启动，RPC共享≤10rps/429锁存停。
证据T001/R044B-HIGH-COUNTEREXAMPLES.json、R044B-LUNA-SPEC.md、R044B-LUNA-DISPATCH.json。
