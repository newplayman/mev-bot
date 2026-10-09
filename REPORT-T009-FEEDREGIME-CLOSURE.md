# T009 影子成交评估管线 Feed 时期与来源元数据闭合交付报告 (feedregime_closure_agy2)

## 0. 交付物基本信息与全局状态
- **任务编号**: T009 Feed Regime Closure
- **交付包标识**: `feedregime_closure_agy2`
- **交付根目录 (B 指定)**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/feedregime_closure_agy2`
- **执行分支**: `r20/census-t009-feedregime-closure-retry`
- **基线 Commit (Base)**: `7d8ef5e67002c50da8cca6f1c7f1888c4997f64e`
- **交付 Commit (Current)**: `a4988b011cf8d72c8d5d6fdf84f37826515e22c9`
- **工作区状态**: clean (`git status --porcelain` 输出长度为 0)
- **候选准入判定 (Candidate Accepted)**: `false`
- **节点状态**: `node0` (零真实节点部署)
- **全局运行状态**: `STOP` (受固定硬截止时间 `HARD_DEADLINE = 1791505800.0` 门控阻断)

---

## 1. 最小闭合：Feed 时期与来源元数据全链路对齐

### 1.1 闭合链路贯穿
元数据从 Owner 进程启动、CLI 命令行传参、Runtime 运行时实例，完全向下传递并严格注入所有输出产物：
```
owner (t009_nodeactivate_owner.py)
  │  --feed-regime DELAYED_FEED_ONLY
  │  --feed-evidence-event-utc 2026-10-09T00:16:00Z
  │  --feed-evidence-lag-ms 500
  │  --feed-evidence-note USER_REPORTED_NOT_INDEPENDENTLY_MEASURED
  ▼
CLI & Runtime (t009_shadowfiller.py)
  ├── validwindow: valid_window_start.json & runtime_evidence.jsonl
  ├── footer: block_footer_fsync_pending, block_footer, complete_footer_durability
  ├── API: api_poll_evidence.jsonl (api_response, api_order_observed)
  ├── Fill: fill_events.jsonl (fill_entry)
  ├── Evaluations: evaluations.jsonl (obj & classification)
  └── Summary: verdict_dict (feed_regime_metadata & top-level fields)
```

### 1.2 统一字段规范与数值
各层产物中写入的标准化字段如下：
- `feed_regime`: `"DELAYED_FEED_ONLY"`
- `feed_regime_event_utc`: `"2026-10-09T00:16:00Z"`（将原 owner 缩写 `00:16Z` 补全为完整 ISO-8601 UTC 字符串）
- `feed_lag_ms_user_reported`: `500`（用户通报延迟毫秒数，整型）
- `feed_regime_evidence`: `"USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"`（来源归属为用户通报，非独立测量）
- `official_main_feed_restored`: `null`（Python `None`，JSON 序列化为 `null`；文本当中标记为 `UNKNOWN`）
- `healthy_ws_alone_proves_restore`: `false`

### 1.3 双向映射与旧字段兼容
通过 `normalize_feed_regime_metadata()` 实现对既有旧字段（`regime`, `event_utc`, `reported_lag_ms`, `user_reported_event`, `evidence_source`, `collector_measured`, `status`, `reason`）的完全兼容保留。旧脚本读取原有键名依然生效，新脚本读取标准化键名亦能获取同一来源数据，绝无替换破坏历史 raw 记录。

---

## 2. 跨 Event 比较/聚合阻断与 TYPED_PERIOD_MISMATCH 守卫机制

### 2.1 阻断规则
依据第一性原理与严谨性纪律：
1. **禁止跨 Event 拼凑**: 用户事件前（Pre-Event）与用户事件后（Post-Event）属于完全不同的网络与信息环境，严禁将两段记录合并计算 3 小时连续跨度、正机会率或 capture$/h。
2. **禁止将未知当正常**: `UNKNOWN` 状态的 regime 严禁自动假设为 Pre-Event 正常 feed。
3. **真实跨 Event 阻断**: 当比较、重放或聚合数据时，若记录中包含不同 `feed_regime` 或不同 `feed_regime_event_utc`：
   - 验证函数 `validate_records_feed_regime_consistency` 返回 `(False, TYPED_PERIOD_MISMATCH:...)`；
   - 裁决生成器标记 `typed_period_mismatch = True`，`status = "TYPED_PERIOD_MISMATCH"`；
   - 样本状态判定为退化 `DEGENERATE`，从总有效判定中剔除；
   - 动态判据拼装明确生成警告文案，拒绝输出聚合盈利或有效时间跨度。

### 2.2 本机 WS 独立性与缺证保 Unknown
- 本地节点 Nitro WS 连接正常（`healthy_ws = True`）仅证明本地与本节点 RPC 环回正常，**决不证明官方主 Feed 已恢复**（`official_main_feed_restored` 严格保持为 `None` / `null`）。
- 严禁进行任何针对 `feed.mainnet.chain.robinhood.com` 的网络探测。
- 净额（Net Profit）与 Gas：在无链上 exactcall 测算凭据下，净额状态严格保持为 `"Unknown"` / `"UNMEASURED_NO_CALLBACK_EXACTCALL"`。
- 真实早于 Fill（`would_discover_first`）：在缺证前提下保持 `False` / `Unknown`，禁止粉饰先发优势。

---

## 3. 离线全套测试验证

测试套件运行严格遵守外置盘临时目录规范（`-p no:cacheprovider -o tmp_path_retention_count=1000000 --basetemp=...`），全部 5 个测试文件共 71 项用例全部通过，退出码为 0。

### 3.1 测试执行命令与耗时
```bash
python3 -m pytest -p no:cacheprovider -o tmp_path_retention_count=1000000 -v \
  tests/test_t009_nodeactivate_owner.py \
  tests/test_t009_evidence_closure.py \
  tests/test_t009_feedregime_closure.py \
  tests/test_t009_forwardquote.py \
  tests/test_t009_shadowfiller.py
```
- **耗时**: 8.48 秒
- **通过数量**: 71 / 71 (100.0%)
- **失败数量**: 0
- **退出码 (Exit Code)**: 0

### 3.2 关键测试用例对应点
1. `tests/test_t009_nodeactivate_owner.py`:
   - `test_packaged_owner_waits_for_gate_then_starts_and_stops_only_its_children`: 验证 owner 启动 collector 命令行中准确传递 `--feed-regime DELAYED_FEED_ONLY`, `--feed-evidence-event-utc 2026-10-09T00:16:00Z`, `--feed-evidence-lag-ms 500`, `--feed-evidence-note USER_REPORTED_NOT_INDEPENDENTLY_MEASURED`；验证 `owner_state.json` 中完整记录统一时期元数据。
   - `test_malicious_env_clock_cannot_bypass_expired_deadline_cli`: 验证恶意环境变量注入无法绕过硬截止。
   - `test_production_real_clock_is_strictly_expired_stop`: 验证生产代码在真实时间下严格执行 STOP。
2. `tests/test_t009_feedregime_closure.py` (新增专用套件):
   - `test_normalize_feed_regime_metadata_bidirectional_compatibility`: 验证元数据双向兼容映射与 `official_main_feed_restored=None`。
   - `test_cross_event_or_mixed_regimes_rejected_as_typed_period_mismatch`: 验证预/后混合或不同 event_utc 触发 `TYPED_PERIOD_MISMATCH` 阻断。
   - `test_feed_regime_metadata_propagates_to_all_pipeline_artifacts`: 真实全链路 mock 验证，断言 `valid_window_start.json`, `runtime_evidence.jsonl`, `api_poll_evidence.jsonl`, `fill_events.jsonl`, `evaluations.jsonl`, `summary` 全部包含同一 ISO 时间戳与来源元数据。
   - `test_local_healthy_ws_does_not_prove_official_feed_restore`: 验证即使本地 WS 处于 healthy 状态，官方 feed 恢复判定仍保持 `None` (Unknown)。
3. `tests/test_t009_evidence_closure.py`:
   - 验证连续 parentHash 连续性、durable fsync 边界、有效窗口确立时序。
4. `tests/test_t009_forwardquote.py`:
   - 验证多 tick 报价加载与 8words/16ticks/64calls 门控。
5. `tests/test_t009_shadowfiller.py`:
   - 验证单单隔离、坏单处理、禁止官方 feed 直连、gas 未测算阻断等。

---

## 4. 交付文件清单与真实 SHA256 对账 (Manifest)

交付物完整保存在 `B/ops/t2/census/T009_shadowfill/feedregime_closure_agy2/`，清单如下：

| 文件相对路径 | 大小 (Bytes) | SHA256 校验和 |
|---|---|---|
| `package/feed_source_proof.json` | 723 | `991a8df8e67274de6aebd5e19751c2d655bf6b10d2d79149bf3b168e71aeaf8b` |
| `package/requirements-t009.txt` | 436 | `9fd52f1b9076a7222ad27b24e8042bb69fdf5dcbd21f3edd8097288048f4ecd0` |
| `package/tools/chain_census/nodeonly_health_watch.py` | 23793 | `023e52eb6b0da8002997183a8ef8e1938ba0959a46a3b9c3986c51ae021a4105` |
| `package/tools/chain_census/nodeonly_log_summary.py` | 8102 | `c824a860ccee2287445582157dafa4e37428360180be3e261b04588b7f8605e4` |
| `package/tools/chain_census/nodeonly_rpc_gate.py` | 18610 | `0a80708ede71fecf361a6174c9586282a58cf36674193bd9e00f7b29ed618fe9` |
| `package/tools/chain_census/nodeonly_stop.py` | 5679 | `d0a2c9365ba4a56c1e66fe9a142a4de820cf9367294b9947430425e8750c0561` |
| `package/tools/chain_census/nodeonly_supervisor.py` | 34878 | `ec1e79a1f7200c0e08a30dc6507fc135a4ab0e6f497d8c79a6cf1a0e532d96ac` |
| `package/tools/chain_census/t009_nodeactivate_owner.py` | 10676 | `91f01b37b8ec13e60fdf40394597f88a1efb23194a0fbff138c977cd8234597a` |
| `package/tools/chain_census/t009_shadowfiller.py` | 200548 | `3c26ed510c0a209e6d5650da08b301f10c05d9de8adf4b0b8903282a250f53ab` |
| `package/config/primary_explicit_standard_v3_catalog.json` | 194114 | `5477ea88685969b989574ea636039b3a8fa35988da2e6bfede79d1c5ee5a9dec` |
| `package/tests/test_t009_evidence_closure.py` | 30720 | `2bab9061e305bc28acdd67c047425ac32aa5a0cb27a9e817927f048190b4f211` |
| `package/tests/test_t009_feedregime_closure.py` | 14397 | `bbfd509d54317f33cb831d4568126c4cadc381cc5ecd765e764aa82ac8773640` |
| `package/tests/test_t009_forwardquote.py` | 28176 | `d56e97af0b13997120f6cc19169fea32674a159c7c9384324d8a43259a478dec` |
| `package/tests/test_t009_nodeactivate_owner.py` | 10679 | `6c3adec0f45170fd054f88b3c3281d47f9552b6f793d68210952d70f8589c287` |
| `package/tests/test_t009_shadowfiller.py` | 62510 | `d12905bdfc2c03c362c2252ad2d2bc3b55714ab543158e30137de453378e9605` |
| `candidate_verdict.json` | 966 | `f948bf813b5bf934c99c5123d467e2a9b34360e2272e61fc1f93f6b4a6dc6eeb` |
| `test_results.json` | 568 | `bf6e37e96c4df976a16ec5c739db8c6fce7c3bf88a408713d29a502e48aa4f95` |
| `test_suite_stdout.log` | 7796 | `2467ae5848bb2ca8454b5dfd4f828a556fe43a137e72153835564493ea65ea72` |
| `manifest.json` | 3693 | `4025c898c6aa9882200dc89d2d0c64483756317bc2d042ee16d13a6976ce7628` |

---

## 5. 兼容历史数据原则与未决工程缺口披露

### 5.1 历史记录兼容原则
1. **不回填、不重写**: 既有旧记录、历史 snapshot（如 `T009_nodepaired_snapshot_20261008T140603Z`）以及既有日志保持物理原样，绝不就地篡改旧文件。
2. **绝不将 Unknown 转为 0**: 在缺少 exactcall gas 测算凭证时，净利与先发优势必须如实保持为 `"Unknown"` / `None`，严禁通过 `0` 或空值冒充无成本盈利。
3. **读取兼容层**: 上层分析脚本通过 `normalize_feed_regime_metadata` 可以透明解析新老两种 schema 的 summary 数据。

### 5.2 真实工程缺口披露（严禁实盘冒进）
1. **回调机制未链上部署**: 链上缺乏 prototype 38c200b5 部署凭据与执行权限，无法测算全流程真实 gas，净利无法确证。
2. **真实 3 小时连续窗口未达成**: 历史数据因包含 sampling gaps，有效连续窗口不足 10800s，且真实 valid_start 缺少完整 fsync 凭据。
3. **官方主 Feed 未恢复**: 官方主 Feed 依然处于阻断状态，当前本地数据仅反映 delayed feed 下的观测，不可作为主流抢块的实盘依据。
4. **解封前第三轮审计判定**: 维持 **NO-GO**。
5. **后续工作**: 未来的 3h 新独立 source / runtime 合同 / fees 与真实时序仍待父级与一级主脑进行统一验收与授权。

---

## 6. 最终交付结论与执行状态
- 本地源码与测试提交完成：Commit `a4988b011cf8d72c8d5d6fdf84f37826515e22c9`
- 工作树干净（Commit Clean）
- 全量测试 71/71 通过，真实 Exit 0
- 产物写入 B 指定新目录：`B/ops/t2/census/T009_shadowfill/feedregime_closure_agy2`
- 候选准入维持 `candidate_accepted: false`, `node: node0`
- 完成真实交付，全局执行 **STOP**。
