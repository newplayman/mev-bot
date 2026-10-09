[BLOCKED] Alchemy启用待凭据引用；RH公共轮询池已交付并运行，取消的是合计2rps上限。
- 已读用户09:24Z重复通知和INBOX R-G02；原先agy优先派发、两次失败后Luna high验收合入d1d616e3。
- 当前按每端点默认2rps、硬上限5rps、共享SQLite pacing/429退避；不是RH合计2rps。
- 本次官方产品核实：Alchemy支持表列Robinhood Mainnet，https://www.alchemy.com/docs/reference/node-supported-chains 。
- 检查仅环境变量是否配置，没有读取/打印任何key内容；RPC_RH_ALCHEMY_HTTP及常用API_KEY/FILE引用均未配置。
- 用户凭据引用已异步询问，只需环境变量名或文件路径，不发送key；未扫描任意密钥文件。
- 补丁worker8d64105d/ffd92cd4/7630fd7b已验收，cherrypick主树aa3af102/1574957c/1b6365d2；独立worker clean。
- UNKNOWN能力严格失败关闭；Alchemy只允许实际通过的chain/head，未测archive/call/log/tx不启用。
- 初始化验证chainId4663和head；共享冷却前后检查，HTTP/RPC429写指数退避；错误构造/异常日志不含URL/token。
- probe用量和实际Alchemy路由尝试/成功/原因分计；generic fallback_events不再冒称Alchemy份额，<10%仍是目标未测结论。
- 配置opt_in=true，凭据缺失仍disabled；二级实际metadata构造alch_enabled=false、probe0/attempt0，4publicaliases可用。
- 三级完整20passed；二级实际UNKNOWN+HTTP/RPC429参数化3passed0.02s、构造异常脱敏1passed0.01s。
- 输出外置gen/rpc_pool/fallback_fix1/test_runs/pytest_full6.log、t2_capability_cooldown.log、t2_request_redaction.log。
- 独立shasum验workerstdout=675e371688b764103ba9bdda99d5c04e100ac30eede4918f78e0d31649b02db5。
- 当前G002b后台仍使用既有public端点与已加载版本；未为本补丁重启任何进程。凭据具备后再验证账户/能力。
- 初次R-G02禁删事故仍见REPORT-RG02.md，已上报，不由文件R-G04追认解除。

- R-G05后续：指定env文件存在且变量引用非空；2026-10-09 11:49Z共享pacer一次chainId探测HTTP403，未取得0x1237。阻塞已从缺引用变为提供方拒绝，原因UNKNOWN，不打印值/响应体、不盲重试。
- 二级核probe raw SHA32337be261637752d380581d2714910f5b03dd4d32772ebe5beff9486a9b8e55；报告REPORT-G002B-ALCHEMY-GZIP-PROBE.md合入51654858；公共池继续。
