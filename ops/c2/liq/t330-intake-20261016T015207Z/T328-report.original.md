# T328 T322真实池执行器税证据非作者独审报告
- 审查任务: T328 | 业务任务: T322真实池执行器税证据非作者独审 | 审查时间: 2026-10-16T01:49:24.578189+00:00
- 审查主体: 复核者 PID=73103 (模型 gemini-3.8-flash high) | 原作者 PID=51308 (已退出 rc=1)

## 1. 产物完整性与硬线纪律审计
- 输入源清单: 扫描文件数 = 15 / 15, SHA256与原MANIFEST全量匹配数 = 15 / 15 (差异 = 0)
- 核心原件SHA: pool_context_tax_sim.py=fb9189c09ba820bc..., REPORT=ffff37e983bc14eb..., LEDGER=a13430114ac1ef4f...
- 硬线安全扫描: 扫描 Python 脚本 5 个, 命中禁止删除指令数 = 0 (0命中符合硬线)
- 测试沙箱复跑: 本地隔离目录 socket 封网执行 test_mock_simulator.py, exit_code = 0 (7/7 pass, 耗时 0.000s)

## 2. 模拟账本流水与RPC采样核验 (RPC-SIMULATE-LEDGER)
- 账本记录总量 = 962 笔 (eth_call=492, eth_simulateV1=468, eth_chainId=2)
- 原生Base64与SHA256核验: 校验笔数 = 962 / 962, 摘要篡改数 = 0, 记录包含执行PID = [379215, 397918]
- 抽样独立核验 (4笔): Seq 3/5/7/17 均为 5-call 序列, senderDebit - recipientCredit 损耗严格为 0 wei, 差值 0 bps
- 真实状态分布: 5步全部为0x1成功数 = 452, 中途revert数 = 16 (Run 1参数溢出所致, Run 2全修复)

## 3. 基准 2 池与 16 候选全链路上下文实测核定
- 影子基准 2 池上下文: 评测上下文数 = 8 / 8, 3 档金额 (微量/Trace量/1.5倍量) 平账 0 wei 成立数 = 8 / 8
- 16 笔事件候选分类: 总分母 = 16, 诊断路线确证数 = 12 (75.0%), 阻断/未覆盖数 = 4 (25.0%)
  * 阻断详情: Row 08(AI缺slot), Row 13(SPY缺slot), Row 14(NOT_FOUND隔离), Row 16(SEA/ABYSS缺slot)
  * 确证清单: ['01', '02', '03', '04', '05', '06', '07', '09', '10', '11', '12', '15'] 局域模拟损耗 0 wei

## 4. 关键缺陷与判据退化审查 (重大技术缺口)
- 缺口1 (执行器历史无代码): baseline 状态块 88338270 早于真实 executor 部署; simulateV1 请求 stateOverrides 中 code override 数 = 0 (仅 slot stateDiff)。EVM 实际在 0-code EOA 环境运行, 合约特异税 (contract-specific tax) 判为 UNPROVEN
- 缺口2 (4 would blocks 未覆盖): 目标块 [89679511, 89679518, 89679519, 89679522] 覆盖数 = 0 / 4 (0.0%), 历史测试最大块 88864606 距最早 would 块 89679511 相差 814905 个区块 (>81万块), 上下文完全未覆盖
- 缺口3 (调用者语义降级): 模拟使用 validation:false 伪造顶级 from: pool 直接转账, 绕过生产中 pool.swap() 内部执行及防重入锁语义, 存在范围差
- 缺口4 (判据外推不可采信): 历史小样本 12 笔局域 0-code 模拟通过, 绝对不可等同于 live 生产放行授权

## 5. 独审总决与资金安全裁定
- 资金放行裁决: STRICT_BLOCK (严禁放行生产资金)
- 裁定原因: 存在 4 项实质性技术缺口 (执行器无码模拟、4 would blocks 0覆盖、swap语义绕过、未证明slot)
- 纪律结论: 本次独审维持技术真实性记录, 不改作者原件, 0新增RPC, 真实记录技术缺口。