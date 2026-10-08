[BLOCKED] T-003b 等待 T-005 统一 Blockscout adapter

已完成无网络的数据管道框架和官方来源核对；尚未采集历史日志。R004 要求 T-005 公共池 + Blockscout 先验收。本地只读观察到 T005 草稿 `get_address_logs(chain,address,page=...)` 能触达 v2 地址日志，但暂未提供兼容 `module=logs&action=getLogs`，而其游标参数接口尚不能表达完整 `next_page_params`。已将接口需求发给 root。

实现位于 `research/base/blockscout_census.py`，不包含网络传输、不直连或独立计数；等待由 T-005 RpcPool adapter 注入页读取函数。官方文档确认兼容 getLogs 每次最多 1,000 条，v2 地址日志响应含 `next_page_params`。具体 URL、cursor 与错误语义仍需由通过验收的 adapter 实测并写入运行 spec。

T005 执行器已告知计划提供 `get_blockscout_logs(chain, address, params)`，v2 `next_page_params` 原样透传，attempt 共用 request ID/attempt ID；接口尚未就绪或验收，故不调用。根据 root 抽读已修复：hex/decimal `logIndex` 规范化、事件 payload/hash 冲突检查、cutoff 窗口过滤（越界结果保留于 raw 页但排除统计）、完整过滤器 fingerprint，以及只有索引头证据达到 cutoff 才能标记完成。v2 缺 blockHash 时不合成，按 malformed/coverage 缺口处理。最新框架验证：`python3 -m unittest discover -s tests -p 'test_blockscout_census.py' -v`，5 项通过，包括 `test_v2_cursor_pages_keep_request_ids_and_prove_exhaustion`、`test_payload_conflict_for_same_identity_is_a_dispute`；其他 3 项覆盖来源计数争议、游标循环、未验证索引头/超 cutoff。`python3 -m py_compile research/base/blockscout_census.py` 与 `git diff --check` 通过。

旧 factory 尚未确认。当前官方 Base 页面列出 factory `0x8557a9a33b573dc4403708c5a8746a52648374ea`，但其当前部署信息不足以排除历史 factory；后续必须核 Blockscout 创建记录和官方历史部署材料。当前 pair 种子来源为外置 `base-research-data/T-003/base_current_factory_pairs.jsonl`，需运行时复核 91 行与地址完整性。

当前没有冻结 cutoff、API request ID、扫描日志、coverage 结果、竞争者统计或 PnL 数值；不得将任何数字解释成全历史结果。网络请求预算计数为“尚未开始”，最终用量仅读取 RpcPool ledger。待数据阶段启动时需保存 raw pages/cursors/checkpoints、source-specific coverage/dispute、spec hash、cutoff hash，并在外置 `base-research-data/T-003b/` 控制总量小于 5 GB。

`[NEED-APPROVAL]` 如需 The Graph 交叉核对而公共免费端点必须使用 API key，由用户自行申请免费 key；此项不阻塞 Blockscout 主来源扫描。

官方网页来源：Blockscout Logs module RPC endpoints（https://docs.blockscout.com/devs/apis/rpc/logs）；Blockscout API v2 OpenAPI（https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml）；PoolTogether Base deployments（https://dev.pooltogether.com/protocol/deployments/base/）；factory reference（https://dev.pooltogether.com/protocol/reference/liquidator/tpdaliquidationpairfactory/）；官方 subgraph 配置（https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/subgraph.base.yaml）。

在 T-005 adapter 验收前保持暂停正式抓取；通过通知到达后继续，不把该接口等待作为 T-003b 最终空交付。
