[FIXED] G009 HTTP 200 JSON-RPC Rate Limit Backoff & Error Classification

- 执行状态：三级 agy flash 离线修复完成；未启停 collector、无 live RPC、无新 probe/IP/alias。
- 修复内容：在 tools/onchain_research/gen_g009_multichain.py 增强 JSON-RPC rate limit 识别；对 HTTP 200 -32005 rate limited 与 429 触发 shared pacer 指数退避与最多 3 次有界重试；耗尽后抛出可审计 RpcRateLimitError，保留失败 gap 且严防 query range 误二分。
- 原失败记录：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g009/hyperevm/manifest.jsonl 中块段 47827344–47827393（UTC 2026-10-09T14:51:59.896Z，error: {'code': -32005, 'message': 'rate limited'}）。
- 进程声明：正在后台运行的 Monad(PID 50957) 与 Sonic(PID 50958) 保持原样运行，未加载此修复代码。
- Candidate Commit SHA: fee4229e (HEAD)
- 候选文件 SHA256：
  - tools/onchain_research/gen_g009_multichain.py: eaeba394a5ad623a6a9b40987acf44431490bd5ac57c9f0d2334f79e7b1efbd7
  - tests/test_gen_g009_rpc_backoff.py: d81c1cc60e73ee84cb8a4130610d7659dc8cc62cae862f2ef20c3e556dfd441e
- 测试验证（针对性离线测试，无 live 网络）：
  - pytest -q tests/test_gen_g009_rpc_backoff.py -> 7 passed (5.05s)
  - pytest -q tests/test_gen_g009_rpc_backoff.py tests/test_gen_g009_analyze.py -> 11 passed (5.08s)
- 审计说明：重试记录原始响应 body/UTC/code/attempt 序号；测试用例采用 synthetic mock 重放（明确非实时数据）。
