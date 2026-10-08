[DONE] T-002b 端点清单、能力探测与公共池实现已随 T-005 提交
结论：Base-only 低频实测、公共优先路由、统一 ledger 与方法级能力 manifest 可供后续只读审计调用；OP 未请求任何端点。
机会证据：PublicNode/Tenderly 的 1–1000-block logs 成功；mainnet/developer-access 的 100k 历史 eth_call 成功，详见外置 probe 和能力文档。
限制：Blockscout TLS EOF、Flashblocks WS 首帧不通；Alchemy占比、配额基线和未测历史深度均 unknown。
下一步：root 抽查两个关键测试后放行 T-003b/c；旧 T003 census 需先改用 RpcPool。

实现和实测细节、测试命令、账本唯一计数定义、历史深度边界与安全限制见同提交 `REPORT-T005.md` 及 `docs/base/T002_RPC_CAPABILITY_CN.md`。完整探测记录保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/public_probe.json`，共享账本在 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`。没有写入共享 RPC_USAGE/状态板/TASKS。
