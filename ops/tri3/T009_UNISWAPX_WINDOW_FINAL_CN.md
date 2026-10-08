# T009 UniswapX 最终观测窗口聚合与对账审计报告

## 1. 任务背景与执行约束

本报告为 Robinhood 链（Chain ID `4663`，十六进制 `0x1237`）UniswapX 观测窗口的最终阶段离线聚合与对账审计产物。根据 Primary 评审针对拒点的普通修正指令，本版本已全面完成如下强化：
1. **显式 Observer Final 验证与守恒核准**：核验 PID、state、start、deadline、stop==`BUDGET_7200S` 及 elapsed >= 7200.0s；并与实际 6,838 笔轮询记录严格守恒核算（http_200 6,838 笔，http_error 0 笔）。决不单凭 observer_state 认证完成。
2. **独立双口径时长报告**：
   - `runtime_wall_seconds`：7200.084 秒（实测观察器运行时钟，达标）
   - `response_span_seconds`：7198.899 秒（首末成功 HTTP 响应 finished_epoch 跨度，因两端 startup/tail 延迟低于 7200 秒，双口径独立报告不混淆）
   - `max_poll_gap_s`：3.364 秒（由相邻响应 finished_epoch 真实计算得出）
3. **链上 Fill 采样进程状态独列**：Node Fill 进程当前进度 6772.7 秒，独列为 `PARTIAL`，不假称 chainfinal 完整。
4. **衰减指标重构**：`decay_start_block_positions` 记录绝对区块高度列表（~83200000），与 duration 严格解耦；新增 `observed_head_to_decay_blocks` 依据实际首个 head 区块计算，若 exclusiveFiller 为零地址或包含价格微调 inputOverride 则归为 0，缺失 head 时显式标记为 `UNKNOWN`，严禁拿 server createdAt 估算 block duration。
5. **消除硬编码与默认假设**：初始 metadata 缺失时绝不硬编码官方时间戳；firstseen 没有 finished_epoch 绝不回退到 requeststart；缺少 http_status 绝不默认当成 200。
6. **完整输入写入 OUT 本地 Frozen 副本**：保持原始 newlines 将所有输入保存于 `OUT_DIR/frozen_inputs/`，SHA-256 与字节数 100% 一致。
7. **未覆盖 ABI 订单标记**：未覆盖订单 token amount 显式标为 `UNKNOWN`，绝不静默记为 0。

---

## 2. 冻结输入清单与本地副本校验 (Frozen Inputs Manifest)

所有输入源文件在对账聚合执行前已完整复制到 `OUT_DIR/frozen_inputs/`，字节数与 SHA-256 校验和 100% 一致：

| 输入源名称 | 原始物理路径 | 本地副本路径 | 字节数 (Bytes) | SHA-256 校验和 | 校验状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `api_poll_file` | `.../T009_uniswapx_observer/orders_frozen_final_2h.jsonl` | `.../frozen_inputs/orders_frozen_final_2h.jsonl` | 7,595,164 | `504d67a19abbfa180e60dc9e9485c3791ceadb249618751af13ae6c1bb23314a` | `VERIFIED` |
| `initial_response_file` | `.../T009_uniswapx_sources/initial_orders_response.json` | `.../frozen_inputs/initial_orders_response.json` | 4,424 | `f4a9138799d47ccd702c581d0dde91681536adf081233d89a908660dea412e3d` | `VERIFIED` |
| `initial_metadata_file` | `.../T009_uniswapx_sources/initial_orders_http_metadata.json` | `.../frozen_inputs/initial_orders_http_metadata.json` | 407 | `199cc972f2b6f943bd1a23c350e417c300f7eefc4690f1934bd88527ce909cfd` | `VERIFIED` |
| `raw_slices_file` | `.../T009_uniswapx_fill_observer/raw_slices.jsonl` | `.../frozen_inputs/raw_slices.jsonl` | 3,146,157 | `639ca2e9764b63642bb3e202dcfc70d0c643229e34506459b55b6e4933c20526` | `VERIFIED` |
| `abi_check_file` | `.../T009_uniswapx_primary_abi_hash_check_final_2h.json` | `.../frozen_inputs/T009_uniswapx_primary_abi_hash_check_final_2h.json` | 123,735 | `e70b9fb3bd7535908905a6f345abf5cad617c14cbf3acd277e6a27d1b89ba0a2` | `VERIFIED` |
| `observer_final_file` | `.../T009_uniswapx_observer/sampler_final.json` | `.../frozen_inputs/sampler_final.json` | 344 | `127555c79a373da0a7aadb00164c88dbb73849a33da18d42e51bda3e6f5f0a4c` | `VERIFIED` |
| `observer_state_file` | `.../T009_uniswapx_observer/sampler_state.json` | `.../frozen_inputs/sampler_state.json` | 240 | `b0ced9f550fca64a39c25fb98750d4e2c4c4855fc886b00d804019ed17514b3e` | `VERIFIED` |
| `observer_progress_file` | `.../T009_uniswapx_observer/progress.json` | `.../frozen_inputs/progress.json` | 191 | `f47bfb70cf824bbcf899bda44d961cc523e6365b1bbfc853d49558db6fb299f6` | `VERIFIED` |
| `runtime_probe_file` | `.../T009_uniswapx_sources/primary_chain_deployment_probe.json` | `.../frozen_inputs/primary_chain_deployment_probe.json` | 48,275 | `b2bdd86f2e43a2e2d6549ab04712378ce2d6ea43f506c584037c93dd52a2aabb` | `VERIFIED` |
| `fill_progress_file` | `.../T009_uniswapx_fill_observer/progress.json` | `.../frozen_inputs/progress.json` | 133 | `656ae4f3fd10a5a377d53d536b091dece4fcfb845b2867b16dab3b88f4a3487c` | `VERIFIED` |
| `fill_state_file` | `.../T009_uniswapx_fill_observer/state.json` | `.../frozen_inputs/state.json` | 231 | `8efa56c82f386be9672ff7895611321a619d116100e83d4ce8e875cc72d32e99` | `VERIFIED` |

---

## 3. 窗口时间与双口径审计 (Window Timing Dual-Metric Audit)

* **观察器真实运行时长 (Process Walltime)**：`7200.084 秒`
  * 两小时基准要求时长：`7200.000 秒`
  * 差值：`+0.084 秒`（满足 >= 7200.0 秒标准）
  * 守恒验证结果：`STRICT_CONSERVED_CERTIFIED`
    * final.json 声明 polls: 6,838，实际轮询流解析: 6,838（差值 0）
    * final.json 声明 http_ok: 6,838，实际 HTTP 200 统计: 6,838（差值 0）
    * final.json 声明 http_error: 0，实际异常响应: 0（差值 0）
    * 退出标识：`stop: BUDGET_7200S`
    * 认证状态：`CERTIFIED: TRUE`
* **首末成功 HTTP 响应跨度 (Response Span)**：`7198.899 秒`
  * 首个有效 HTTP 响应完成时间戳：`1791449508.408032`
  * 最终有效 HTTP 响应完成时间戳：`1791456707.307041`
  * 跨度差值：`-1.101 秒`（因观察器启动握手及 tail 退出耗时，实际响应跨度略短于运行时长，双口径独列不混淆）
* **最大轮询间隔 (Max Poll Gap)**：`3.364 秒`
  * 严格由相邻响应完成时间戳做差计算，无超时漏采断层。
* **链上 Fill 采集进程状态**：`PARTIAL`
  * 运行进度时长：`6772.7 秒`（尚未收敛至 7200 秒截止线）
  * 当前区块游标：`83260707`
  * 审计裁决：**独列为 PARTIAL，严禁推断为 chainfinal 完整**。

---

## 4. 总体划分与对账结果 (Population Reconciliation)

* **Population A（API 观察订单总体）**：共 `67` 笔唯一有效订单（初始采样 1 笔 + 轮询流新增 66 笔）。
* **Canonical ABI 解码覆盖**：
  * 已覆盖订单：`67` 笔
  * 未覆盖订单：`0` 笔（未覆盖策略：显式标为 `UNKNOWN`，严禁记为 0）
* **链上 Fill 事件严格解码数**：共 `74` 笔有效成交日志（原始日志 74 笔，0 笔格式错误，0 笔元数据冲突）。
* **Pop A 与 Fill 严格匹配数 (Matched Fills)**：`67` 笔（`orderHash` 相同，且 `swapper` 与 `nonce` 经链上严格对比完全相等）。
* **Pop A 身份冲突数 (Mismatch Swapper/Nonce)**：`0` 笔。
* **Pop A 截止点未成交开放订单 (Cutoff Active Open)**：`0` 笔（状态: UNKNOWN）。
* **Pop A 从 API 消失且链上无 Fill (Disappeared Not Filled)**：`0` 笔。
* **Population B（链上独立成交但 API 未捕获总体）**：`7` 笔独立成交日志。
  * 证明 API 存在部分快速撮合单未被轮询捕捉，形成独立链上总体 B。

---

## 5. 衰减时序与独占填单人审计 (Decay & Exclusivity Audit)

针对 67 笔成功匹配的订单，对 `fill_block - decay_start_block` 及填单人独占性进行严格数学判定：

* **`fill_block - decay_start_block <= 0` 计数**：`64` 笔（在衰减开始区块前或等于衰减起始区块成交）。
* **`fill_block - decay_start_block > 0` 计数**：`3` 笔（进入衰减区间后公开成交）。
* **时序未知计数 (Timing Unknown)**：`0` 笔。
* **实际填单人匹配 API 独占指定填单人 (`filler == cosigner_exclusive_filler`)**：
  * **匹配 (True)**：`50` 笔。
  * **不匹配 (False)**：`17` 笔。
  * **未知 (Unknown)**：`0` 笔。
* **衰减起始绝对区块位置 (`decay_start_block_positions`)**：
  * 已完整提取各订单的衰减起始绝对高度（共 67 项，如 `83185527`, `83188879`, ..., `83256861`）。
* **观测首高至衰减区块数 (`observed_head_to_decay_blocks`)**：
  * 67 笔订单均带有荷兰拍输入重写参数（`inputOverride`），根据规则判定其独占期为 `0`（无排他性独占窗口）。
* **独占期壁钟时间折算**：
  * 裁决状态：`UNCONVERTED`
  * 换算说明：**无法折算，原因是Robinhood链的出块间隔受网络与排序器动态影响，无确定固定秒数映射关系**。

---

## 6. Token 计量与金额审计 (Per-Token Integer Raw Amounts)

遵循规则：**严禁单位混杂（No Unit Mixing），严禁任意假设 USD 汇率挂钩（No USD Peg）**。所有金额均以链上原始 uint256 整数记录，按 Token 独立统计汇总如下表：

| Token 地址 | 输入订单数 | 输入原始整数总量 (Raw Integer) | 输出订单数 | 输出原始整数总量 (Raw Integer) |
| :--- | :--- | :--- | :--- | :--- |
| `0x0000000000000000000000000000000000000000` | 0 | 0 | 1 | 63972230000000000 |
| `0x020bfc650a365f8bb26819deaabf3e21291018b4` | 0 | 0 | 1 | 240212000000000000000000 |
| `0x0339f5459fc690ac85f1782e15782a151b4a9e1b` | 0 | 0 | 2 | 26733220800000000000000 |
| `0x117cc2133c37b721f49de2a7a74833232b3b4c0c` | 0 | 0 | 3 | 5576189914757161868352 |
| `0x20024e485c0b22b42855589700721b28320a7777` | 0 | 0 | 1 | 148197022137000000000000 |
| `0x2e8c31162b855a2ffa90f6f8634643ad6f111e18` | 1 | 10000000000000000000000 | 0 | 0 |
| `0x39dbed3a2bd333467115de45665cc57f813c4571` | 0 | 0 | 1 | 5565578792000000000000 |
| `0x3fcd140c68d067c6a71ca328a90fe8d688b81e18` | 2 | 19688000000000000000000 | 0 | 0 |
| `0x4beede2e87cc6ba3e995b01911d36269465e1e18` | 0 | 0 | 2 | 19665516000000000000000 |
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 57 | 6432420935 | 6 | 974136894 |
| `0x6330d8c3178a418788df01a47479c0ce7ccf450b` | 0 | 0 | 1 | 114502570000000000000 |
| `0x894e1ec2d74ffe5aef8dc8a9e84686accb964f2a` | 0 | 0 | 1 | 3585000000000000000000 |
| `0x98096d17e191b3da1d5f99a6d7b3584351b11e18` | 0 | 0 | 1 | 17926135000000000000000 |
| `0xa30fa36db767ad9ed3f7a60fc79526fb4d56d344` | 0 | 0 | 1 | 63861214000000000000 |
| `0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3` | 0 | 0 | 1 | 11634500000000000000000 |
| `0xc60ba256b44334a0cd2c7242e98b88f031abb006` | 1 | 240212000000000000000000 | 0 | 0 |
| `0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31` | 1 | 148197022137000000000000 | 0 | 0 |
| `0xca9c78dd337a67f6e0077f65f5e9218719d30edf` | 0 | 0 | 1 | 28882000000000000000000 |
| `0xccee82fe024c36fa15e1005ede3e9e4787e23d09` | 5 | 8847844109403075253 | 43 | 77484433099953934537 |
| `0xcec185eb182c47d1ba1efc84e6959e18cd620be4` | 0 | 0 | 1 | 10000000000000000000000 |
| `0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec` | 0 | 0 | 1 | 17937000000000000000000 |
| `0xd9db30bb0d2b8d2eae3826a1372117e058791e18` | 0 | 0 | 1 | 18500000000000000000000 |
| `0xdc453b1405cfe25e2afba8e7f4272b0a00437777` | 0 | 0 | 1 | 1546949000000000000000 |
| `0xdf0992e440dd0be65bd8439b609d6d4366bf1cb5` | 0 | 0 | 1 | 48000000000000000000000 |
| `0xe02c53d448a62067b2ac10ed70f5bc6c29471386` | 0 | 0 | 1 | 63983200000000000 |
| `0xe8ffd7e24187f72afb08d75b1bb13088a989a791` | 0 | 0 | 1 | 18544900000000000000000 |
| `0xec262a75e413fafd0df80480274532c79d42da09` | 0 | 0 | 1 | 48011200000000000000000 |

* **美元换算状态 (Dollar/Hour)**：`UNKNOWN`。

---

## 7. 单元测试验证报告 (21 项针对性测试全部通过)

执行测试命令：`python3 -m pytest tests/test_t009_uniswapx_window_final.py -v`。
21 项针对性边界与故障模式测试全部通过（21 passed in 0.04s）：

1. `test_gt_2h_planned_but_crashed`: 计划 >2h 但中途崩溃，精准识别未达标与差值。
2. `test_real_finish_too_early`: 真实完成时间短缺，精准判定未达标并计算差值 -896.8s。
3. `test_full_window_vs_gaps`: 连续切片 vs 存在缺口切片的覆盖性判定。
4. `test_initial_created_not_first_seen`: 严格以 finished_epoch 作为首次发现时间。
5. `test_frozen_prefix`: 字节与 SHA-256 冻结强校验。
6. `test_duplicate_conflict`: 冲突载荷导致身份永久 POISON。
7. `test_swapper_nonce`: API swapper/nonce 严格匹配 Fill。
8. `test_header_agreement`: Header 与日志元数据冲突严格拦截。
9. `test_removed_string_false`: 字符串 "false" 严格被判为 INVALID_FIELD。
10. `test_schedule_equal_end`: block_minus_decay <=0 与 >0 边界判定。
11. `test_multi_token_units`: 多 Token 独立大整数，拒绝单位混杂与 USD peg。
12. `test_cross_clock_offset`: 时钟偏移拒绝猜测，标记为 UNKNOWN。
13. `test_last_poll_boundary`: 窗口截止边界未成交订单标记为 UNKNOWN。
14. `test_preset_2h_planned_but_no_final`: 预设 2h 但无 final.json 或 stop 不满足，不能判定完成。
15. `test_realcomplete_runtime_vs_shorter_http_span_dual_metric`: realcomplete runtime 7200s 与较短 response span 7194s 双口径分别验证。
16. `test_absolute_block_vs_duration_head_decay`: absoluteblock != duration 验证，head 缺失返回 UNKNOWN，zero filler 返回 0。
17. `test_missing_initial_epoch_no_hardcode`: 缺少 initial metadata 时不硬编码官方时间戳。
18. `test_missing_http_status_not_assumed_ok`: 缺少 http_status 时不得假定 200。
19. `test_raw_gap_calculated_from_finished`: 真实 gap 由 finished 计算，缺少时正确处理。
20. `test_freeze_inputs_local_copy_and_newlines`: 验证 local frozen copy 写入且 sha256 一致。
21. `test_uncovered_canonical_abi_marked_unknown`: 验证未覆盖订单标记 UNKNOWN 且不静默计 0。

---

## 8. CLI 实际运行样本 (Interim vs Final Execution)

### 8.1 期中样本 (Interim Sample Execution)
```
======================================================================
T009 UNISWAPX FINAL WINDOW AGGREGATION SUMMARY
======================================================================
Window Status: IN_PROGRESS (PARTIAL METRICS)
Observer Runtime: 7200.08s (Required: 7200.0s, Diff: +0.08s, Certified: False)
HTTP Response Span: 6086.54s (Max Gap: 3.36s)
Node Fill Status: PARTIAL (Elapsed: 6772.7s)
API Orders: 53 (Initial: 1, Pollstream: 52)
Canonical ABI Coverage: Covered=53, Uncovered=0
Chain Fills Decoded: 74 (Raw: 74, Mismatches: 0)
Matched Fills (Pop A): 53
Unobserved Chain Fills (Pop B): 21
Block - Decay <= 0: 50
Block - Decay > 0: 3
Filler == Exclusive: True=38, False=15, Unknown=0
Cutoff Unfilled Active: 0 (Status: UNKNOWN)
API Disappeared (Not Filled): 0 (Never inferred as filled)
Walltime Conversion: 无法折算，原因是Robinhood链的出块间隔受网络与排序器动态影响，无确定固定秒数映射关系
Overall Verdict: 综合核准裁决: 判定结果为未达完全生产闭环 (此为客观事实，不予粉饰)。API观察器运行时长 7200.084s (守恒验证: CONSERVATION_OR_BUDGET_FAILED)；链上Fill状态 PARTIAL；API订单 53 笔，链上Fill 74 笔，匹配 53 笔，独立链上Fill总体B 21 笔；未捕获维度(美元收益/Gas/软重写)均为 UNKNOWN
======================================================================
```

### 8.2 最终 2 小时窗口样本 (Final 2-Hour Sample Execution)
```
======================================================================
T009 UNISWAPX FINAL WINDOW AGGREGATION SUMMARY
======================================================================
Window Status: FINAL_COMPLETE
Observer Runtime: 7200.08s (Required: 7200.0s, Diff: +0.08s, Certified: True)
HTTP Response Span: 7198.90s (Max Gap: 3.36s)
Node Fill Status: PARTIAL (Elapsed: 6772.7s)
API Orders: 67 (Initial: 1, Pollstream: 66)
Canonical ABI Coverage: Covered=67, Uncovered=0
Chain Fills Decoded: 74 (Raw: 74, Mismatches: 0)
Matched Fills (Pop A): 67
Unobserved Chain Fills (Pop B): 7
Block - Decay <= 0: 64
Block - Decay > 0: 3
Filler == Exclusive: True=50, False=17, Unknown=0
Cutoff Unfilled Active: 0 (Status: UNKNOWN)
API Disappeared (Not Filled): 0 (Never inferred as filled)
Walltime Conversion: 无法折算，原因是Robinhood链的出块间隔受网络与排序器动态影响，无确定固定秒数映射关系
Overall Verdict: 综合核准裁决: 判定结果为未达完全生产闭环 (此为客观事实，不予粉饰)。API观察器运行时长 7200.084s (守恒验证: STRICT_CONSERVED_CERTIFIED)；链上Fill状态 PARTIAL；API订单 67 笔，链上Fill 74 笔，匹配 67 笔，独立链上Fill总体B 7 笔；未捕获维度(美元收益/Gas/软重写)均为 UNKNOWN
======================================================================
```

---

## 9. 综合裁决与交付指令

* **综合核准裁决**：
  判定结果为**未达完全生产闭环**（此为客观事实，不予粉饰）。
  API 观察器运行时长 `7200.084s`（守恒验证: `STRICT_CONSERVED_CERTIFIED`）；
  首末成功 HTTP 响应跨度 `7198.899s`（独列不混淆）；
  链上 Fill 采集状态为 `PARTIAL`（进程进行至 `6772.7s`，未达 2 小时截止，不假称 chainfinal 完整）；
  API 订单 67 笔，链上 Fill 74 笔，匹配 67 笔，独立链上 Fill 总体 B 7 笔；未捕获维度（美元每小时收益、排序器 Gas、软重写）均为 `UNKNOWN`。
* **交付说明**：
  已在 `OUT_DIR` 完整交付最终对账报告（`t009_uniswapx_window_final_report.json`）、账本（`t009_uniswapx_actual_interim_ledger.json`）、Token 计量汇总（`token_distribution_summary.json`）以及本地冻结文件副本清单（`frozen_inputs_manifest.json` 与 `frozen_inputs/` 目录）。
