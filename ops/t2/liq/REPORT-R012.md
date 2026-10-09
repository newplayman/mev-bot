[BLOCKED] R012按一级审查返修已派新luna medium；等待冻结与新独立复审。
- 基线91e90f4d：旧C两次独立失败后的journal修复仅作代码复用，未现场放行；当前执行器严格按R012 medium。
- 新CLI PID94221/session3126，branch liq/r012-send，SPEC=T001/R012-SEND-SPEC.md；只离线mock、零网络/零真签名，不生成用户live命令。
- B1 gas估算/L1分量；B2窄LOSS_ACK；B3canonical发送host冲突及>5msINVALID；B4持久跨run账本；B5只读preflight-only；M1持久warm连接/M2hex文本key/M3受控缺字段均待冻结实际tests。
- R013：新块Chainstack、call官方、Alchemy兜底；canonical配置用Chainstack且code仍校验hostconflict；本轮不读取真实endpoint值或env。
- 完成后另开全新独立luna复审，记录B/M逐条commit与test名。现场preflight命令由一级之后交用户，目前不输出live命令。
- 优先级C2原窗16:38实际审计/16:45截止 > R012 > R011A/B；不会为返修延长或重启C2。
