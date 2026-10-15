# T192 定向独审独立审计报告 (Non-Author High)

- 审签角色: 独立非作者模型 (reviewer_uuid: UNKNOWN, script_pid: 55194, author_uuid: 01a13b70-334d-7e31-b459-41195823c178)
- 总裁决: ACCEPT (范围: code diff + recorded replay full boundary only; 生产授权状态: False)
- 任务1 (代码diff与不变性): PASS (改动文件: 5, 不变核验: 7, 差值: 0)
- 任务2 (15 Raw逐项核验): PASS (核验数: 15/15, 差值: 0, estimateGas initcode SHA匹配: True)
- 任务3与4 (回放与签名边界): PASS (RPC调用: 15/15, 差值: 0)
  - 交易字段: nonce=318 (差值: 0), gas=4165346 (差值: 0), maxFeePerGas=60120000 (差值: 0)
  - 有效费用: 250420601520000 wei (差值: 0 wei), value=0, to_absent=True
  - 状态快照与账本: fresh类型=dict, 账本事件=['bootstrap', 'reserve', 'unknown'], sign/send/net=False
  - 回放日志SHA256: 6565dfc471e1e323d6a53b7c769f8d59d31850447d5e674deb95087867054e83 (与作者日志预期匹配: True)
- 任务5 (86项清单与回归测试): PASS (清单项数: 86, 闭包匹配: True)
  - 离线全量回归: exit_code=0, 实测执行用例数=85 (耗时: 4.548s, 预期>=85)
  - SmokeBundle.verify: exit_code=0, FrozenBundle.verify=PASS
- 任务6 (正拒例继承与安全扫描): PASS (安全违规项: 0, 差值: 0)
  - 原候选前后指纹: b57bb5b74a386cce97364ac5e02184aa14090a7f194dd66d3d6c047eb2b05384 (文件总数: 10121, 前后完全未变: True)
- 交付物清单: review.json, diff.patch, security-scan.json, source-sha-manifest.json, raw-verification.json, T192-full-regression.*, REPORT.md
- 审计执行总耗时: 7.09s, 退化状态标记: DEGENERATE=False (全项样本量充足)
