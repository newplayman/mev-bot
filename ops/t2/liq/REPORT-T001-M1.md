[DONE] T-001-M1 三级派发里程碑；T-001 整体验收进行中。

- 已重新读取 INBOX T-001；用户【一级07:48Z】恢复执行，L1优先。
- 独立工作树/分支已实际创建：liq/l1-contract、liq/l1-predict、liq/l1-timer、liq/l2-shadow，基线均2894abdf。
- L1合约/资金路径：l1_contract，luna-high（用户及本线SPEC明确要求）；定时器：l1_timer，luna-medium。
- L1预测：agy flash，PID29504，监督session80034；L2脚本/白名单：agy flash，PID29520，监督session46645。
- ps抽查两agy进程均S且存活；最初nohup丢失已改40min前台监督，空日志保留，不计任务失败。
- spec/日志/交付目录：ops/t2/liq/T001/；完整调度记录见TASKS.md。
- 现阶段其余三级离线；合约只读RPC新增≤1rps已授权，真实fork须走限速代理；现有预测器约0.3rps，合计≤2rps。
- 合约需真实验证5% NET税、即时解包、V4深度与至少5笔历史清算；未知机制必须安全拒绝。
- C1 NOT_RUN/待三级交付；C2 Ohio≥6h/≥3事件尚未开始；C3命令仅在完整零发送彩排后交用户。
- L2 48h尚未开始；脚本验收后准备Ohio独立研究目录，不触碰~/rh、系统或生产服务。
- 未真实广播/部署/充值、未读取真实私钥、未启动实盘；无权限升级请求。
