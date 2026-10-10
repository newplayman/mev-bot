[ESCALATE] R044 A/B交付已验收，均未达到完整运行/分析标准；原准备预算到期，未启动冒烟。
A：PID18309于16:00:28Z exit0；fc6779f7/实现01d355d7存在，工作树clean，diff --check通过。
A二进制根核SHA256=f076752d7682127b12769b7fc144dd8f17c1fe6834aafd17fae252b153d39d88；gate根复跑8/8通过。
A阻断1：RUN_PLAN默认本机8545且chainId=42161，应为第三方免费RH端点、4663。
A阻断2：未配置--node-ws，也无HTTP→WS bridge；引擎仍默认本机8548，未实现要求的第三方状态源。
A阻断3：runner吞engine退出码；smoke判据不查900s、真实更新/区块、禁方法次数；正常结束还直接杀sampler，summary可能缺失。
根反例：elapsed=1s、engine_exit=1、blocks=0、blocked_methods=1，交付验收表达式仍返回PASS；不可放行。
A阻断4：CPU终止与summary/监督标志有竞态；2h固定优先选预生成shrink1，未绑定实际PASS watchlist。
A仪表/分析接口：tri在主线程dequeue打到达戳；两腿token/direction和完整decision时序未闭合，旧tax有效性仅manifest声明。
B：PID25937于15:49:59Z exit0；f37e2f0存在，仅两份未跟踪spec；direct CLI --help exit0，根复跑19/19通过。
B接受的修复：CLI、dict metadata/V4身份、coverage SHA/窗口/空响应核验、hook排除和实测请求峰值。
B尚缺：两腿真实方向；完整Transfer/flashloan/native gas/tax/同块价格净流；N+1可达性，不能给完整命中/误报/漏报/净利。
B READY明确DIAGNOSTIC_PACK_ONLY_NOT_FULL_METRICS_READY，真实数据和研究指标均PENDING，未合入运行线。
三级违规记证：先前READY delete-add后恢复；返修两次help日志落/tmp，未删除。原始交付/日志保留。
B退出到本次根终验超过15min，属于本线验收时效失守；独立守护已发通知，不能以测试通过掩盖。
实际失败计数：A flash-high第1次=FAIL；B high第1次及luna medium（一次小返修后）=FAIL；medium plan-only仍spec问题不计。
下一档已准备待审spec：A luna medium、B luna high，建议各40min；没有派新PID，不绕过16:04:35Z冻结总准备期限。
证据：T001/R044-FINAL-PACK-REVIEW.json；原日志/退出JSON在外置codex-t2/r044-shadow；A/B分支均保留。
Ohio冒烟/2h未运行；无钱包加载、签名或发送。待一级重新分配返修预算，修复后才能按900s PASS→notify→7200s执行。
