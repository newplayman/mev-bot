禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录只用 tempfile.mkdtemp() 只建不删。
你是三级 agy gemini-3.8-flash-medium，任务 T218：0 RPC 诊断 T217 heartbeat_not_fresh。只分析，不修代码、不部署、不 SSH、不运行任何真实 RPC/HTTP，不读密钥或 approval.json，不扫描仓库、不 unittest discovery。只写 OUT。
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-t217-heartbeat-0rpc-diag-wm5dqhcp
证据：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-t216-authorized-once-q8bqaj2a 内 TRIAL-SNAPSHOT-01..08-EXEC.json（stdout 是 JSON 字符串）、FINAL-READONLY-AUDIT-EXEC.json、DIAG-READONLY-CAPTURE-EXEC.json（若尚未出现可等最多15秒后写缺失），以及 APPLY-EXEC 等非授权文件。不要读 approval.json。
冻结源码：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-realhead-approved-retry-n5lsw4im/observer_trial_control.py（0953b7b7），其 bundle/gen_c112_base_shadow.py（1bee0c55）和 bundle/drpc_free_keyed_transport.py。禁止导入这些模块，纯 AST/文本分析；不要碰5模块。
事实：用户14:02:48唯一试跑，14:08:47 observer1501101/monitor1501102起，启动315.2917s成功，14:14:03起 watch，14:15:33第90.005s heartbeat_not_fresh STOP，3有效样本lag38/34/32，429=0。注意真实进程约406s，90s是观察窗，不能混写。最终229paid attempts/4580CU/$0.001374，source未变/gap9。批准已用尽，不自动重跑。
要求：解析所有原始snapshot，生成每次heartbeat内容timestamp/采集UTC/age/mtime(若有)/cursor/head_read_age表，计算相邻内容timestamp间隔及缺口。结合实际 heartbeat 写入调用位置、poll/处理块/summary节流，判断：A设计不匹配(追块循环心跳>30秒)；B读错路径/时钟；C真卡顿。证据不足必须 UNKNOWN，不能从30秒采样捏造逐秒完整写入历史；mtime只证明最终写，不是全事件日志。还原失败时最后可证心跳、推算年龄范围，区分停机后final heartbeat与失败时心跳。
给最小修法：优先不改5模块，但禁止由controller伪造heartbeat freshness/放宽30/6/3，明确若无合法不改模块方案则最小必改哪行/函数。只写建议 patch 文本，不修改原文件。不增加试跑或新RPC。列出离线反例(一轮耗时>30s、真实卡顿、路径错、时钟错)和需要验证的事实，不谎称已跑runtime。
交付：计算脚本(只读取证据、写OUT，禁止网络)、TIMELINE.json、DIAG.json、REPORT.md（数值与JSON对齐，引用 source:line）、PROPOSED.patch(可选)。报告生成必须从计算数据构建，脚本结束能用条件翻转结论。不要跑完整项目测试。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
最多240秒，交部分证据也可，不得编PASS。
