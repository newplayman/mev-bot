# RH-T154 非作者独立复核收口报告 (总决: ACCEPT)
- 审定时间: 2026-10-15T10:41:43Z | 模型: gemini-3.8-flash-high | 审核UUID: UNKNOWN | 执行PID: 81056
- 审查项① 来源凭据: 判据=PASS | 反例通过=8/8 (通过率 100.0%)
  实证: 取消活PID校验(已退役PID=999999999通过=True) | 绑定dispatch/output/blob SHA与元数据 | 篡改/自审全阻断
- 审查项② 清单与Pins: 判据=PASS | R7清单53项匹配=53/53 (差值 0) | 继承不变量=7/7 (差值 0)
  实证: SmokeBundle.verify()退出码=0 | 旧清单R2-R6保留为历史 | 远程迁移需挂载完整git blob
- 审查项③ 夹具修复与复跑: 判据=PASS | 补全deployment_address/calldata | 违规删除调用扫描数=0
  作者留存原件: head_gate首次失败exit=1 (原因: SMOKE_CAP_EXCEEDED断言不匹配)
  受影响复跑: head_gate 14例 exit=0 (原耗时 0.023s, 复跑 0.028s, 差值 +0.005s)
  受影响复跑: early_smoke 17例 exit=0 (原耗时 1.019s, 复跑 1.04s, 差值 +0.021s)
  受影响复跑: t148_qual 23例 exit=0 (原耗时 3.605s, 复跑 3.365s, 差值 -0.240s)
- 样本分离与退化检查: unit_test_only=True与生产分离 | 样本n=53+7+54=114无退化
  退化指标: worker_real_rpc 分母为0 (0/0) 标 DEGENERATE_EXCLUDED (符合0真实RPC约束)
- 只读预飞计划: 目标=ubuntu@18.188.1.151 | 限额=46次 (预计=25, 余量=21) | 速率<=2.0rps
  硬隔离: 0 key读取 | 0 生产锁acquire/release | 0 生产账append | 0 签发/发送(sendRawTransaction硬阻断)
  物料缺口(3项): GAP-01(远程git缺review blob) | GAP-02(缺跨日跨sender对账) | GAP-03(缺已审plan物料)
- 结论: 三项diff实证核准；远程只读干跑计划就绪，因物料缺口前置阻断，待root齐备后由一级裁决执行。
