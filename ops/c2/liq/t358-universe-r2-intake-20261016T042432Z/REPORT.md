# T352 (业务T349) K1宇宙定向质量R2审查报告

### 1. 执行与任务元数据
- **执行环境**: agy2 gemini-3.8-flash effort high (attempt 2); 独立单模型运行, 无转派子模型.
- **模型真实PID**: 73255 (读取自 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/universe-quality-r2-20261016T035544Z/dispatch.json`).
- **复核类型**: `reviewer.kind = "AUTHOR_SELF_CHECK"` (作者复核自查, 如实记录, 非独立第三方复核).
- **盘位产物**: Mac ROOT `evidence-20261016T035544Z`, AMD REVIEW ROOT `/data2/liq-universe-quality-r2-20261016T035544Z`.

### 2. 多源解析与7日K1全量人口覆盖 (必修项1)
- **多源解析**: 真正解析全部7源, 消除R1伪读与未用缺口.
  - K1-7D `route_exec_rows.jsonl`: 491行, 491 tx, 357池, SHA `cdf34c06...`
  - K1-7D `competition_rows.jsonl`: 203行, 203 tx, 230池, SHA `62a7ddd2...`
  - K1-7D `exec_events.jsonl`: 203行, 203 tx, 7日全量, SHA `28937d92...`
  - 日源 `stage1c.jsonl`: 1616行, 1616 tx, 223池, SHA `c6506430...`
  - 日源 `stage3.jsonl`: 353行, 353 tx, 113池, SHA `a14984e7...`
  - 日源 `cand.json`: 1616项, 1616 tx, 223池, SHA `30312533...`
  - R5对照库 `exec_registry_r5.json`: 56行, 56 tx, 62池, SHA `3992987c...`
- **7日K1人口逐事件全Legs注册状态判定**:
  - 总事件: 203笔. 判定结果: COMPLETE=79笔 (38.916%), PARTIAL=114笔 (56.158%), MISSING=10笔 (4.926%).
  - 逐日COMPLETE覆盖: 10-08: 19/47 (40.426%), 10-09: 5/19 (26.316%), 10-10: 14/21 (66.667%), 10-11: 8/25 (32.000%), 10-12: 7/26 (26.923%), 10-13: 5/17 (29.412%), 10-14: 21/48 (43.750%).

### 3. V4与V2核心定性纠正 (必修项2、3)
- **V4 PoolKey确权**: 121个V4池虽具备KEYT自洽, 但缺链上 `Initialize` 原始response/trace原件; 禁全链扫描补采, 依规如实排除入 `missing_initialize_evidence` (121个), 不虚报已验证; hook!=0排除368个, 缺key排除45个; currency0=0原生ETH不假冒WETH.
- **V2工厂费率确权**: 匹配已验 `v2_fee_table.toml` (SHA `5595032f...`), 确证33个V2池 (工厂0x8bce... 30bps共28池含已知夹具0x8803..., 工厂0xc802... 0bps共4池, 工厂0xa95d... 25bps共1池); 其余16池因工厂未验排除入 `fee_unverified`.
- **池宇宙汇总**: 候选池850个, 支持登记299个 (V3 266 + V2 33), 排除551个. 依据规则全量池 `production_eligible = false`.

### 4. 安全采集器、离线复核与资金安全裁决 (必修项4、5、6)
- **安全采集器 `collector_v2.py`**: 闭合失败pacer导入, socket硬阻非127.0.0.1:8547, 禁用proxy与redirect, 单响应cap 16MiB, checkpoint连续性校验, 2次连续正常健康恢复机制. 离线单测 `test_collector_safety.py` 6项全绿.
- **解码复核 `verify_decoding_v2.py`**: 重建119批请求核对 `req_sha256` 0差错; 119个响应磁盘原件核对 `resp_sha256` 0差错; 1891个call ID无重复无缺失; int24使用规范32B符号扩展解码; seq 1, 61, 119及5池逐字节校验全PASS.
- **禁删调用扫描 `scan_forbidden_calls.py`**: 交付脚本命中0项, 判定 `CLEAN`.
- **资金裁决**: 判据动态计算, 结论装配为 `ACCEPT_REGISTRY_METADATA_ONLY_NO_CAPITAL_RELEASE`. 明确因缺乏全链Initialize证据及tax/engine验证, 生产资格全部为false, 资金放行严格REJECT.
