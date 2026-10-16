[ESCALATE] T425 给T1J：唯一SMOKE live在signer阶段失败，未观察到提交，禁止重试；只读+合成key定位to地址校验。

- 原始 t2 报告 ops/t2/liq/REPORT-T273-LIVE-001.md SHA 8a1dfca82a867299f76019c1336a6e245512317cc891e3d2a25f78d32d5dba8f，09:03:53Z唯一live命令rc2，预签gate通过后SIGN_FAILED_REDACTED；submit-audit缺席、无交易hash。不能声称签名器内从未生成任何签名字节。
- 实盘机eth-account0.13.7，完全离线合成key/chain31337(非RH交易)、同一结构对照：to=部署地址小写抛TypeError invalid fields(to)，仅转EIP-55 checksum后正常返回；production key读0、RPC0、无raw签名落盘。源create_entrypoint.py:255-257吞异常、early_smoke.py:607直接传小写deployment_address。此为可复现阻断，实际异常细节仍被生产代码REDACTED，不能把复现当生产原始异常日志。
- 2026-10-16T09:09:39.326217+00:00 ownOhio3只读：latest=pending=319，余额1798090000727195 wei，相对预签余额差0。submit-audit仍不存在。发送RTT/gasUsed/gasUsedForL1/receipt均UNKNOWN(无txhash)，不填0。
- ledger末2原行已只读取：reservation rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb，nonce319，预留9360000000000 wei；unknown terminal=false。保留预留/UNKNOWN，不写生产账本、不释放、不换nonce、不重试。
- t2外层CLI key_read=false 为硬编码错误：构造R2FileSigner在sign调用前已按引用读key，不以此字段声称未读key；C2本次只读核查及合成测试未读生产key。
- 交一级裁修：to EIP-55最窄规范化、from校验/实际依赖合成测试、真实key_read状态字段、UNKNOWN结案与是否重试需用户/t2原文；本线不改资金代码、不向t2下指令。
- T1I三项自持：批量原文NOT_READY；v31d只待T1J抽核转预检、不自行起；bootstrap有效至10/17 00Z，过期须重做readonly+终审，失败后旧预飞不当再发授权。
- 原件 ops/c2/liq/t425-smoke-sign-failure-readonly-20261016T090750Z，原生产现场保留。
