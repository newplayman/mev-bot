[DONE] L1 最终版 S1 主网闸门与单测已补齐

- `tools/base_liq/sender/s1_gates.py`：借款币地址+USDC/WETH/EURC/cbBTC 标识白名单；已验证代码、无转账税/rebase/pause-blacklist/proxy/hooks；仅 Chainlink/Morpho 官方 oracle；退出深度≥2×repay；主流 $500、其他 $200。
- 出价 tip ≤ min(预期利润 10%, $1.50)；日 gas 固定 $4、日尝试 20；72 h、前三次后人工评估、10 次评估点；累计净亏 $10 / ETH 余额 $40 / `LIVE_STOP_BASE` 停机。
- 仅一条 allowlisted HTTPS RPC，4xx/429 熔断、瞬时错误指数退避；S1 每笔需匹配 S0 event_id；早退仅在回执含 `NotLiquidatable()` 且 gas<60k 时单独计数，缺 revert data 时保守按普通尝试计。
- config 示例 `live:false`；`run_s1.sh` 使用配置与显式 ack。S1 按逐笔广播、收据和 PnL 结算，机会路径保持 encode→sign→broadcast，无同步 RPC。
- 验证：`python3 -m unittest test_sender`（sender 目录）21/21 PASS；mock 时延 0.139 ms；`py_compile` PASS。未连主网、未签发/广播。
- 风险/交接：运行前 c2 填入精确 token 地址及抵押品审查元数据；公共 RPC 不提供 revert data 时，健康早退仍计入 20 次上限。
