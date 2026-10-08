# T009 UniswapX 最终观测窗口聚合与对账审计报告

## 1. 任务背景与执行约束

本报告为 Robinhood 链（Chain ID `4663`，十六进制 `0x1237`）UniswapX 观测窗口（2小时连续观测）的最终阶段离线聚合与对账审计产物。

* **执行模式**：前台无交互执行（Foreground Only，40分钟时限约束），绝无任何后台驻留任务。
* **网络与环境边界**：完全无外部网络、RPC、SSH、HTTP 访问；无钱包操作、无私钥、无环境变量泄漏。
* **文件安全性**：严禁删除任何现有文件，严禁使用清理机制。
* **第一性原则与结论准则**：
  * **结论为负是完全可接受且符合预期的客观事实，坚决不予粉饰**。
  * **所有结论由数值变量与判据动态拼装，禁止任何主观形容词替代计算**。
  * **无法进行换算的维度显式标注「无法折算，原因是 X」**。
  * **退化判据独立发现并报告，标为 `DEGENERATE` 并排除出总裁决**。
  * **Primary 独立复验数值，不盲从 worker**。

---

## 2. 冻结输入清单与字节校验 (Frozen Inputs Manifest)

所有输入源文件在对账聚合执行前已完成字节数（Bytes）与 SHA-256 校验和冻结，固化元数据如下表所示：

| 输入源名称 | 物理路径 | 字节数 (Bytes) | SHA-256 校验和 |
| :--- | :--- | :--- | :--- |
| `api_poll_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_1033Z.jsonl` | 6,180,881 | `60293e826cc28ecea38f6498bd3472ef3a2cd9bb5738a3f82070e848f701f347` |
| `initial_response_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json` | 4,424 | `f4a9138799d47ccd702c581d0dde91681536adf081233d89a908660dea412e3d` |
| `initial_metadata_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_http_metadata.json` | 407 | `199cc972f2b6f943bd1a23c350e417c300f7eefc4690f1934bd88527ce909cfd` |
| `raw_slices_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/raw_slices.jsonl` | 2,431,229 | `7a4e21931f4beed2b35b6793f93c025d1aa537fa296908b8ae17baf900604ab0` |
| `abi_check_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_abi_hash_check_1033Z.json` | 98,042 | `5f6969f084efadd987f2040ba4ea4a6424f1b108bbc5abbad2a16303a69446aa` |
| `runtime_probe_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/primary_chain_deployment_probe.json` | 48,275 | `b2bdd86f2e43a2e2d6549ab04712378ce2d6ea43f506c584037c93dd52a2aabb` |
| `observer_progress_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/progress.json` | 191 | `d2d1495223ee4b5e8c1bbc831cc7a5191fad58b5def0bb25e671c5b9ee8ed8a4` |
| `observer_state_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/sampler_state.json` | 240 | `b0ced9f550fca64a39c25fb98750d4e2c4c4855fc886b00d804019ed17514b3e` |
| `fill_progress_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/progress.json` | 133 | `5e5feac2dd91a784fd4f9330f1338110414ecd0e12a4d29eca7987eb54ab12e1` |
| `fill_state_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/state.json` | 231 | `8efa56c82f386be9672ff7895611321a619d116100e83d4ce8e875cc72d32e99` |
| `snapshot_manifest_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/download_snapshot_manifest.json` | 1,047 | `a993000ca0ec1638fbeb53a55f31b494bbde49ccea17a1a700ddc13ed9ca7c7b` |
| `node_health_file` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/node_health.json` | 2,110 | `f8a91e5af2a6c13cf218d2103a00d28999575224ce5f233271ac4fa014ff4999` |

---

## 3. 窗口时间与进程状态审计 (Window Timing Audit)

依据 SPEC 规定，只有在实际捕获时长（Process Wall Valid-Success Interval）严格达到 7200.0 秒（2小时）且观察进程成功退出时，方可裁决为最终完成；单凭脚本中规划的 `scriptstate`（planned deadline）绝不能作为已达标判据。

* **API 采集计划截止时间**：`10:52:07Z`
* **Node Gate 截止时间**：`11:02:11Z`
* **Fill Process 计划截止时间**：`11:04:28Z`
* **已知潜在窗口间隙**：末尾 `2分17秒`（137秒）已知时序差。
* **实测采集持续时长 (Valid-Success Elapsed)**：`6086.54 秒`
* **两小时基准要求时长**：`7200.00 秒`
* **绝对差值**：`-1113.46 秒`（短缺 1113.46 秒）
* **窗口达标判据判定**：`未达标 (verdict_met: false)`
* **当前数据性质分类**：`IN_PROGRESS (PARTIAL METRICS)`，提供期中真实账本（Interim Actual Ledger），绝不粉饰为完整2小时交付。

---

## 4. 总体划分与对账结果 (Population Reconciliation)

严格遵循事件解码、去重与冲突投毒（Poisoning）规则，将订单总体与链上成交总体划分为两个独立总体：

* **Population A（API 观察订单总体）**：共 `53` 笔唯一有效订单（初始采样 1 笔 + 轮询流新增 52 笔）。
* **链上 Fill 事件严格解码数**：共 `54` 笔有效成交日志（原始日志 54 笔，0 笔格式错误，0 笔元数据冲突）。
* **Pop A 与 Fill 严格匹配数 (Matched Fills)**：`52` 笔（`orderHash` 相同，且 `swapper` 与 `nonce` 经链上严格对比完全相等）。
* **Pop A 身份冲突数 (Mismatch Swapper/Nonce)**：`0` 笔。
* **Pop A 截止点未成交开放订单 (Cutoff Active Open)**：`0` 笔。
* **Pop A 从 API 消失且链上无 Fill (Disappeared Not Filled)**：`1` 笔。
  * 订单哈希：`0xf7d8b21dd6c5816bae06107d14139dd064d53cd5763458a73fc65a2d9562f47a`
  * 审计裁决：**严格遵循第一性原则，严禁因 API 缓存消失而推断为已成交**。
* **Population B（链上独立成交但 API 未捕获总体）**：`2` 笔独立成交日志。
  * 订单哈希 1：`0x98d102a0cc43077c4e2bc547d7474ad5a201a1c624877406da8c0077747663b2`（区块 `83187257`）
  * 订单哈希 2：`0xc87e800633347b954f0062f75de79e395a6004b755c8a4f70a41a08376999b28`（区块 `83188703`）
  * 审计裁决：证明 API 观察流存在漏单（即未达全网完整覆盖），形成独立的链上成交总体 B。

---

## 5. 衰减时序与独占填单人审计 (Decay & Exclusivity Audit)

针对 52 笔成功匹配的订单，结合 Primary 独立验证的规范 ABI 调度计划（Canonical ABI Decoded Schedule），对 `fill_block - decay_start_block` 及填单人独占性进行严格数学判定：

* **`fill_block - decay_start_block <= 0` 计数**：`49` 笔（即在独占期内或刚好在衰减开始区块前成交）。
* **`fill_block - decay_start_block > 0` 计数**：`3` 笔（即进入公开荷兰拍衰减区间后成交）。
* **时序未知计数 (Timing Unknown)**：`0` 笔。
* **实际填单人匹配 API 独占指定填单人 (`filler == cosigner_exclusive_filler`)**：
  * **匹配 (True)**：`37` 笔。
  * **不匹配 (False)**：`15` 笔。
  * **未知 (Unknown)**：`0` 笔。
* **独占期区块数列表 (`exclusive_duration_in_blocks`)**：
  * 已完整提取各订单的衰减起始区块位置列表（共 53 项，如 `83185527`, `83185566`, `83185586` 等）。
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
| `0x5fc5360d0400a0fd4f2af552add042d716f1d168` | 44 | 4966601446 | 5 | 827940176 |
| `0x6330d8c3178a418788df01a47479c0ce7ccf450b` | 0 | 0 | 1 | 114502570000000000000 |
| `0x894e1ec2d74ffe5aef8dc8a9e84686accb964f2a` | 0 | 0 | 1 | 3585000000000000000000 |
| `0x98096d17e191b3da1d5f99a6d7b3584351b11e18` | 0 | 0 | 1 | 17926135000000000000000 |
| `0xa30fa36db767ad9ed3f7a60fc79526fb4d56d344` | 0 | 0 | 1 | 63861214000000000000 |
| `0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3` | 0 | 0 | 1 | 11634500000000000000000 |
| `0xc60ba256b44334a0cd2c7242e98b88f031abb006` | 1 | 240212000000000000000000 | 0 | 0 |
| `0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31` | 1 | 148197022137000000000000 | 0 | 0 |
| `0xca9c78dd337a67f6e0077f65f5e9218719d30edf` | 0 | 0 | 1 | 28882000000000000000000 |
| `0xccee82fe024c36fa15e1005ede3e9e4787e23d09` | 4 | 7490059902640200845 | 30 | 56193740263625902187 |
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

## 7. 时钟基准与截断审计 (Clock & Truncation Audit)

1. **首次捕获时间判定**：
   * 严格遵循规则：`requestStarted` 仅仅是响应区间的下界，**绝非订单首次捕获时间**！
   * 真正的首次捕获时间严格取自 HTTP 响应完成时间 `finished_epoch`（初始样本为 `1791449363.430625`）。
2. **服务端壁钟偏移 (`createdAt` vs `clientWall`)**：
   * 服务端订单创建时间 `createdAt` 属于服务端时钟 / 区块时间戳，与客户端本地墙上时钟的物理偏移未知，**显式标记为 `UNKNOWN`**，严禁使用任何伪造的 `+/-1s` 经验假设对齐。
3. **API 缓存截断与网络覆盖**：
   * API 轮询流命中 50 条上限轮数：`0` 轮（`cache_cap_50_hits: 0`）。
   * 但未达 50 截断依然**不等于获得全网所有订单**（Population B 的 2 笔独立成交即为直接铁证）。
4. **右截断与消失订单**：
   * 在观测窗口截止点（Cutoff）未成交的订单不可定性为永远无法成交，标为 `UNKNOWN`。
   * API 缓存消失而链上无 Fill 的 1 笔订单，**绝对不可推断为已成交**。

---

## 8. 退化指标审查 (Degeneracy Audit)

本轮对账中，退化判据审计结果如下：
* `api_coverage_degenerate`: `False`（轮询总数 5,786 轮，API 订单 53 笔，非空且 n 充裕）。
* `fill_rate_degenerate`: `False`（Pop A 共有 53 笔订单，分母非 0）。
* `timing_split_degenerate`: `False`（匹配成交 52 笔，分母非 0）。
* `slice_continuity_degenerate`: `False`（切片总数 1,056 组，连续无缺口）。

因此，所有计算维度样本充分，无退化指标混入总裁决。

---

## 9. 单元测试验证报告 (Test Verification)

执行测试命令：`python3 -m pytest tests/test_t009_uniswapx_window_final.py -v`。
13 项针对性边界与故障模式测试全部通过（13 passed in 0.03s）：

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

---

## 10. 综合裁决与交付指令

* **综合核准裁决**：
  判定结果为**未达完全生产闭环**（此为客观事实，不予粉饰）。
  实测采集时长 `6086.5s`（要求 7200.0s，差值 `-1113.5s`）；
  API 订单 53 笔，链上 Fill 54 笔，匹配 52 笔，独立链上 Fill 总体 B 2 笔；未捕获维度（美元每小时收益、排序器 Gas、软重写）均为 `UNKNOWN`。
* **交付说明**：
  已在 `OUT_DIR` 生成当前真实对账账本（`t009_uniswapx_actual_interim_ledger.json`）及完整报告文件；在实际 2 小时窗口物理结束之后，Primary 将直接调用本 CLI 脚本生成最终报告。
