[DONE] T084 — N-C medium首轮核验：RPC修复有限接受，会计/汇总拒收→high一次
UTC 2026-10-11T06:27:52.704861+00:00
- medium rc0/RESULT和DELIVERY存在；source工作树git status空；census SHA7f88fc0e0bce60e458d6d8021f37028774f66f416841185c76e702355dc86abb实核。
- 本线实跑12 unittest，OK；F1/F2/F4与M9针对性测试过，三链短smoke仅限窗口，不采经济判词。
- T2c前三Gnosis真实tx/receipt/swap日志独立重算：2/2/2 swaps，fee 1470012626380061220/257920784447209884/3447685103322894wei，当前analyze输出存审计。
- 修订真实手续费M10只前三tx.to，遗漏同signer其他失败；trimmed_net未扣observed revert gas，主gate无法使用完整失败覆盖。
- evaluate_gate完整1h/6h正例实际都DEGENERATE(sample_hours<24)，与Base六层/Arc六小时计划不匹配。
- nc_launch未汇总每日/三链docs；按hour去top3会误代日去3；子窗口一次失败阻断其他链，恢复预算丢失败请求。
- 正式长采NOT_STARTED；暂不合入共享census或启动大campaign。保留raw/传输补丁有限证据。
- v2 medium实现FAIL→luna high一次45min；executor86358，runner86355/watcher86356，实际ps已核；截止2026-10-11T07:12:25.016778+00:00。
- high SPEC要求同signer失败费接trimmed、global/day聚合、实际三窗判据、3raw回归、全局有界可恢复预算/日志与报告生成。
- ND high继续，整线共2；第二轮自行部分接受，剩余UNKNOWN，不第三轮。
- 审计NC/T2_AUDIT_T084.json；控制NC/HIGH/；TASKS/状态板同步，notify一级。
