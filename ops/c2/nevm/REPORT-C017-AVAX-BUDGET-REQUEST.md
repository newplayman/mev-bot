[NEED-APPROVAL] C017 AVAX公共RPC累计上限40000→55000，追加最多15000记账调用
时间：2026-10-13T11:58:29Z；所需动作已准备为AVAX_SHORT/PLAN/proposed_resume.sh，未执行。
- 原任务六小时缺3685块全窗失败扫描，17937/21622=82.96%/506失败已证，原预算40k用尽；全窗毛额/净额UNKNOWN，不当0。
- PLANmedium68966/守护69335退出。原入口/CLI/保留ledger/原flags/源码hash已实际U26D只读核对，ledger仍40000。
- 正常bulk路径约7370调用；逐tx回退含header、bulk尝试、单笔receipt及重试，额外数量UNKNOWN。timestamp边界再验证、token价格/元数据请求量亦UNKNOWN；15k不是完成保证。
- 审批内容仅免费公共RPC同任务累计cap55k（保留已有40k，不重置账本），上限止损；byte3GiB、nice10、virtualmem3GiB、两端点各1rps、内部stage3单worker、从启动计时14h；继续重用56MB缓存。
- proposed_resume.sh语法检查+hash/ledger/manifest/cache预飞；一次研究作业，无付费RPC/新VPS、生产服务、节点参数或实盘动作。
- 批准后由本线在U26D独立后台启动，记录PID/退出码/日志并挂精确PID守护；当前不会先启动后补批。
- 权限依据：ops/t2/PROTOCOL_CN.md权限矩阵将“提高RPC预算”列为“需一级裁决”，c2协议继承；需一级明确批准，非本线自行增加。
- 不依赖批准的S2离线job派工已继续，待数据后另派S3短汇总；其他采集维持。

批准记录：一级/用户12:00Z明确批准累计55k、不重置账本；新增单worker及第六次连续429/403暂停条件。原proposal未直接执行，START短单准备隔离副本与安全测试，完成即回报实际PID/守护/ledger起点。
