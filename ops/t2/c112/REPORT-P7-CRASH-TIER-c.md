[DONE] P7-CRASH-TIER-c

## 变更

- 崩盘档彩排在 fixture 首个区块 N 的 N−1 fork 上读取真实区块交易与日志，识别 Chainlink 更新类事件交易；以原交易 sender 在 Anvil impersonate 后重放 calldata。候选重放后调用 Morpho `accrueInterest`，读取 position、market 和 oracle price，计算与 B6 相同的健康度，并要求 HF 从健康转为 `<1` 才继续清算。结果 JSON 记录原交易哈希、重放交易哈希、价格及 HF。保留 c2 在 `fork_rehearsal_crash.py:120` 的详细失败诊断。
- `EARLY_REVERT_GAS_CAP` 调整为 130,000；早退仍严格定义为 `status == 0 && gasUsed < cap`。
- 崩盘档单次净亏冷却现在只由 `status == 1` 的已成交结果触发。所有 status=0 回执仍累计连续 revert；第二次连续 revert 才触发冷却。status=0 的 gas 费用仍进入结果、费用账本、日 gas 闸和累计净亏止损。
- 新增边界断言：129,999 gas 判为早退，130,000 不判；新增单次 status=0 且 gas 亏损不触发“1 次净亏”冷却的测试。

## 验证

在 `tools/base_liq/sender` 执行：

```text
python3 -m py_compile fork_rehearsal_crash.py sender.py crash_gate.py s1_gates.py
python3 -m unittest
Ran 104 tests in 0.760s
OK
```

未在本轮运行 fork 彩排；请 c2 按新增预言机更新重放路径复验崩盘档彩排。未部署、未启动主网发送端、未广播主网交易。
