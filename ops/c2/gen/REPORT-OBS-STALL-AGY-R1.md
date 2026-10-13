[ESCALATE] C-OBS-STALL 诊断与本地修复交付 (待生产裁决，生产零改动零重启)

### 1. 停滞实测事实与原始证据 (UTC)
- 新机 (18.188.1.151 PID 438283): 停滞于块 52526187 (2026-10-12 21:48:48Z), 错误 4652 次, key2 请求 0, CU 0.
- U26D (PID 1463113): 停滞于块 52526120 (2026-10-12 21:46:27Z), 错误 4750 次, key2 请求 6, CU 401 (已锁禁).
- 诊断实测链头: 52540320 (2026-10-13 05:40:10Z), 落后 14133~14200 块 (~7.85h). 原始数据在 DATA/evidence_raw.txt.
- 产出数据尾行: 仅 1 笔真实清算 (块 52526119, tx 0x1b0ad5...418c5, net $74.29). 停滞后 0 记录不证明链上无清算.

### 2. 根因控制流分析 (File:Line)
- 根因 1 (死锁循环): [gen_c112_base_shadow.py:1120-1130](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-observer-stall-20261013/tools/onchain_research/gen_c112_base_shadow.py#L1120-L1130) `process_block(b)` 遇到单块失败直接 `break` 并在下次 poll 重新尝试同一块 `b`，cursor 从不更新且无显式 gap 跳过机制.
- 根因 2 (端点全部耗尽): `publicnode` 对深层历史块 (head - 10000 块及更远) 强行返回 HTTP 403 Archive 要求 personal token; `base_org` 对 `eth_getLogs` 返回 HTTP 429 request limit reached; `key2` 按 10/12 裁决与 cap 禁退避使用.
- 根因 3 (健康假象): [gen_c112_base_shadow.py:1068-1080](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-observer-stall-20261013/tools/onchain_research/gen_c112_base_shadow.py#L1068-L1080) `heartbeat.json` 仅刷新当前 UTC 时间，未校验 `last_processed_block` 与真实 `head_block` 的 lag_blocks，造成监控误判为存活.

### 3. 微量免费端点实测 (<=40 req, 串行 <=0.2 rps, 见 DATA/endpoint_probe_raw.txt)
- publicnode: eth_blockNumber 正常 (HTTP 200); 近端 head-5 getLogs 正常; 深度 <= head-5000 正常; 深度 >= head-10000 及 52526121 返回 HTTP 403 Archive.
- base_org: eth_blockNumber 正常 (HTTP 200); getLogs 全部返回 HTTP 429 limit reached.

### 4. 本地修复架构与改动清单
- 区分持久 403 与瞬态 429: 对 archive 403 抛出 `ARCHIVE_RANGE_EXCEEDED`，不毒化 endpoint 正常权重; 连续重试超限且 lag >= 300 块时记录显式缺口 [from, to] 并对齐至链头附近 (head-5) 继续跟踪.
- cursor 与 gap 持久化: 状态持久化至 `cursor.json` 与 `gaps.jsonl`，重启自愈; 缺口区间不重叠、不倒退、未完成块不记入 processed_blocks (禁止误记为 0 清算).
- 心跳链头新鲜度: `heartbeat.json` 注入 `head_block`, `lag_blocks`, `last_success_at_utc`, `data_fresh`, `gap_status`.
- 变更 Patch: DATA/change.patch (612 行); Git Blob SHA: `tools/onchain_research/gen_c112_base_shadow.py` (`ba554a09be`), `tests/test_gen_c112_base_shadow.py` (`aa5a5dedabd`).

### 5. Mock 单元测试验证
- 执行命令: `python3 -m unittest tests/test_gen_c112_base_shadow.py -v`
- 测试结果: `Ran 10 tests in 0.037s, OK` (含永久 403 产生显式 gap、瞬态 429 自动恢复不跳、链头读取失败不盲跳、cursor 重启持久化、心跳 lag 标脏).

### 6. 历史缺口影响分析与免费补数路径
- S0 在线链路: 10/12 21:48Z 至今实时信号不可信 (STALLED)，但修复上线后跳至近端可恢复最新 B0 捕捉.
- G4 离线已证结果 / G5 历史事件: 块 52501915~52526119 期间的 1 笔清算与 170 笔 B0 记录完全有效，不作废; 停滞区间作为显式 gap 标记，不可假定为 0 清算.
- 免费补数方案: 当前公共免费节点对 14k 块深度的 getLogs 均不可用 (403/429); Base 免费官方无 token 归档源目前为 UNKNOWN. 禁止动用 RH 节点或 key2.

### 7. 部署待批准项 (Pending Escalation)
- [待批准 1] 是否批准将 `ba554a09be` 补丁同步至新机与 U26D 的部署目录.
- [待批准 2] 是否批准重启新机 PID 438283 与 U26D PID 1463113 进程并启用 `--no-key2 --max-stall-retries 3 --max-lag-skip 300`.
- [待批准 3] 停滞区间 52526188~52540320 保持 UNBACKFILLED_GAP 状态，待后续裁决补数源.
