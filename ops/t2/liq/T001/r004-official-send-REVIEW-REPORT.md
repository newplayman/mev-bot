[DONE] T001-R004 official send 独立复审（结论：NOT_READY for production）

审查对象：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r004-official-send-fix`，冻结 SHA `0d5831fea3cb7d3c0f8da4b9a9fd1df763295e05`。
证据：`git rev-parse HEAD` 与冻结 SHA 一致；`git cat-file -e <SHA>^{commit}` 成功；`git status --short` 空；`git diff --check HEAD^ HEAD` 无输出。
改动限于 `bot/liq_wsnet/operator_rpc.py` 与 `tests/test_liq_wsnet_operator_rpc.py`。

定向 fake 验证（均通过）：
- `test_generated_pool_read_probes_cannot_grant_send_and_official_route_is_pinned` + `test_official_endpoint_gate_delay_is_checked_before_transport_opener`：`2 passed in 0.20s`。真实生成 pool / derived measurement 的读能力不授予 send；approved route + `rh_official` alias 唯一选取 `https://rpc.mainnet.chain.robinhood.com`；研究 alias 与 runtime 错误 URL 在 opener 前拒绝；expiry guard 在 opener 前取消。
- 临时 harness：旧 generic pool 自称支持 `eth_sendRawTransaction`，官方 manifest alias 下仍因缺少精确官方 RH send profile 拒绝；`calls=0`。

复核结论：代码将静态 send profile 与 read capability 分离；发送走已授权 `official_rpc` route、manifest `clock_source.rpc_endpoint_alias=rh_official`，并验证外部 pin 的 pool/measurement、精确 alias 与规范化官方 URL。send 单端点，无 fallback/rotate/retry；共享 usage ledger 在请求前 claim，发送前 dispatch guard 在 rate gate 后、opener 前执行。现有 STOP、expiry、clock、source、UNKNOWN、nonce/预算门由 operator 入口保留。

限制：只用本地 fake opener；没有访问 RPC、提交真实交易或验证生产配置。完整生产 READY 仍未成立；外部批准 manifest/pins 与真实运行前闸门需由上级独立确认。
