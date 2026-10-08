[DONE] T-002b Base 补测已验收合并；OP 按 R-001 等用户更正配置
结论：HTTP/REST/WS 统一指定 UA；Base 公共 chainId 成功，不能再将默认 Python UA 的403归为端点永久不可用。
证据：PublicNode/Tenderly 的1–1000块日志成功；三家公共端点在已知成交块51666924成功历史调用，详见 T-005 原始产物。
限制：Blockscout TLS EOF、Flashblocks 首帧失败；跨度真正上限、稳定吞吐及延迟优势仍证据不足；OP零请求。
下一步：Base成果已供 T-003b/c 使用；OP更正后核 chainId=10，本轮不重复派发或网络补测。

实现和实测细节、测试命令、账本唯一计数定义、历史深度边界与安全限制见同提交 `REPORT-T005.md` 及 `docs/base/T002_RPC_CAPABILITY_CN.md`。完整探测记录保存在 `/Volumes/My Passport/Local-Migrations/base-research-data/T-005/public_probe.json`，共享账本在 `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests.jsonl`。没有写入共享 RPC_USAGE/状态板/TASKS。

2026-10-08T17:55:59Z R-002再次复核：T-002提交 `d00a4d985ac685ae92ae15e479c19081518cf5f0` 和 T-002b/T-005提交 `1b1ce2b410ee9d11fc8b73a4559f1035229b5b8f` 均经 `git merge-base --is-ancestor ... HEAD` 实际返回0；HTTP/REST的User-Agent头、WS的user_agent_header均实际读代码核实。此前22项mock与二级两项抽跑通过，详见 ACCEPTANCE_LOG_CN.md；后续归档路由回归亦已核。RPC_USAGE、状态板和TASKS已由二级维护，前段“没有写入”仅指三级初次交付。本次仅复核既有结果，无新增API请求。
