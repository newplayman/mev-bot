[DONE] S1-P7-v2

## 实现

- 崩盘档取消固定 $200 repay 上限；普通档仍保留原抵押品等级上限，其他出价、日 gas、冷却、止损及频率参数未改。
- 新增崩盘档机会截断：`repay = min(原可清算 repay, route_depth_usd / 3)`。按比例向下缩放 `seized_assets`、可选 `repaid_shares`、各跳 `min_out` 和 `est_profit_usd`，记录原 repay 与缩放因子；输入机会采用深拷贝。
- 发送前以截断后的预期利润和既定链上 `minProfit = max(5×gas, $10)` 比较；利润无法覆盖 minProfit 时发出 skip 事件，不签名、不广播。普通档路径不变。
- 新增 `fork_rehearsal_p7_v2.py`：仅接受 loopback 计数代理，在 50293053 fork 做两项本地彩排：idx128 深度截断后成交并核对实际 seized/repaid/profit；高 minProfit 导致 `InsufficientProfit` 回滚并核对代币余额不变。脚本不改写 oracle，不含主网 endpoint。

## 验证

在 `tools/base_liq/sender` 执行：

```text
python3 -m py_compile s1_gates.py sender.py fork_rehearsal_p7_v2.py
python3 -m unittest
Ran 106 tests in 1.466s
OK
```

另以空 `BASE_FORK_URL` 执行彩排入口，返回 `BLOCKED: BASE_FORK_URL is unset`，确认缺少本机代理时不连接或广播。本轮未运行彩排、未部署、未启动 sender；请 c2 运行 `fork_rehearsal_p7_v2.py` 完成 Anvil 两项验证。
