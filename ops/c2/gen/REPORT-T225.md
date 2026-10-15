[ESCALATE] T225：sender553cb746一次非作者high B审不通过，raw log借壳5/5反例被接受。

- root冻结diff/4文件SHA与原5+3测试输出均核；source为sender f6cd2af0/fresh_gate2d82241c。纯验证器实际0RPC反例：异合约/异topic0/异market topic/异borrower topic/缺身份topics全accepted；非作者high42274书面REJECT，root六条结果6/6。
- 实质窄修见SENDER-SCHEME-C-B-REVIEW-T225-CN.md：必须本地核Morpho地址+事件ABI+indexed market/borrower。拒独审建议统一topic3，Borrow/WithdrawCollateral须topic2，另3类topic3。不能由root/agy改发送码；已交一级供t2后续按本人授权处理。
- 测试自动清理7处只作机械改mkdtemp复跑，不作唯一拒收理由；原证据保留，root不运行这些清理测试。未做真实预飞、实际dry/send全path未动态核属未测，不误写实际失败。
- 证据桥新scope T226已另派设计、仍只方案，0生产RPC/不改S0/observer/sender均不运行。本审不默认扩大范围，也不回退/覆盖sender分支。
