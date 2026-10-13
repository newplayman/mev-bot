# [DONE] ND-F 新鲜报价离线修复方案与验收提案

- **核验时间**：2026-10-13T16:16:30Z (北京时间 2026-10-14 00:16)
- **执行属性**：离线单（Zero HTTP/RPC/Live execution），Mac 内存 < 50MB，无网络调用，外置盘无自动清理。
- **目标截止时间**：2026-10-14T04:05:40Z。未通过验收则停，不展开新探索线。

---

## 1. 核心根因与修复架构设计

### 1.1 既有延迟级联根因
1. **多档串行调用阻塞**：旧逻辑在每个采样轮次中，对每个池子执行 4 档 QuoterV2 询价（200/300 各买卖两个方向）加每轮同步 `pool_slot0` 查询，单轮产生 5 次串行 EVM RPC 调用。在公共 RPC 限速及排队影响下，单轮延迟累计达 80+ 秒。
2. **时序严重倒挂（Clock/Sequence Misalignment）**：旧采集器在发起 EVM quotes 之前先行读取 Core L2Book 并计算 `prequote age`，随后落盘。虽然 `prequote age` 显示为新鲜（中位数 495ms，99.86% < 2s），但当完成全部 EVM 调用并发表行时，其 Core orderbook 与底层区块真实年龄已超过 80.7 秒（如 block 48435936 最旧达 80.733s，中位发表延迟 5.1s，84.95% 样本发表时不新鲜）。

### 1.2 修复候选（repair_candidate.py）关键改进
1. **单次轮询单方向交替调度（Direction Alternating Scheduler）**：
   - 每次 poll 仅保留单一标准档位（200 quote units），按轮次在 `buy_base` 与 `sell_base` 间严格交替。
   - 单轮 EVM Quoter 调用数从 4 次骤降为 1 次，消解串行调用链。
2. **解耦并温存 slot0（WarmSlot0Cache）**：
   - QuoterV2 `quoteExactInputSingle` 为独立精确读接口，无需每轮强刷 slot0。
   - slot0 设置显式 TTL 缓存（如 10s）；过期或缺失显式注明 `UNKNOWN_EXPIRED` / `UNKNOWN`，严禁伪造链状态。
3. **双端时序协同新鲜度判定（Mutual Freshness Rule）**：
   - 细粒度分别保留：
     - `core_to_block_diff_ms`：Core 与区块时间差；
     - `capture_age_ms`：Core 到 DEX 捕获时间；
     - `publish_age_ms`：Core 到整行发表落盘时间；
     - `block_to_publish_delay_ms`：区块到整行发表时间。
   - **严禁非对称拼接**：不得以旧 EVM 搭配新 Core（或新 EVM 搭配旧 Core）伪造新鲜；两端在发表时刻必须**同时**满足 $\le 2000\text{ms}$，方可输出 `MEASURED_VALID_FRESH`。
   - 存在未来时钟偏移（$<-100\text{ms}$）或任一端缺失时，严格标记为 `UNKNOWN` 或 `UNKNOWN_FUTURE`，不得当作 0。
4. **严格遵守预算与 4xx 熔断保护**：
   - 沿用 `rpc_per_minute: 40`（$\le 1\text{rps}$）与 `hl_weight_per_minute: 600`。
   - 遇到 429、403 或任何 4xx 错误立即终止（`FatalHTTPError`），严禁无限重试与烧穿公共预算。
5. **保持事实为本与费用分母完整性**：
   - 保留名义 quote unit 与预估费率，分母为 0 或缺失时返回 `UNKNOWN`，不编造可达利润。

---

## 2. 离线测试覆盖与结果证明

离线测试套件位于 [test_repair_candidate.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-t108-audit-20261013/ops/c2/nevm/ND_REPAIR_LIMIT/test_repair_candidate.py)，执行输出记录于 [TEST_OUTPUT.txt](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-t108-audit-20261013/ops/c2/nevm/ND_REPAIR_LIMIT/TEST_OUTPUT.txt)。9 项测试全部通过（Exit Code 0）：

1. **`test_01_old_quote_80s_rejected`**：验证类似 block 48435936（延迟 80.7s）的样本被坚决判定为 `STALE`，禁止输出 `MEASURED_VALID_FRESH`。
2. **`test_02_fresh_positive_sample`**：验证两端均在 2000ms 窗口内的正例，正确评级为 `MEASURED_VALID_FRESH`。
3. **`test_03_missing_or_future_timestamps`**：验证缺少时间戳或严重未来时钟（$<-100\text{ms}$）时，严格输出 `UNKNOWN`，不当 0。
4. **`test_04_prohibit_asymmetric_pairing`**：验证新 Core 配旧 EVM 区块时，坚决拦截并打标 `STALE`。
5. **`test_05_fee_denominator_and_unknowns`**：验证净基点计算、分母为 0 保护及 `UNKNOWN` 传播。
6. **`test_06_request_caps_and_rate_limits`**：验证每分钟不超过 40 RPC 调用与 600 HL 权重。
7. **`test_07_immediate_abort_on_429_and_4xx`**：验证 429 / 403 触发立即熔断，不执行无限退避重试。
8. **`test_08_alternating_direction_scheduler`**：验证单 poll 单档交替调度机制。
9. **`test_09_slot0_warm_cache_ttl`**：验证 slot0 缓存 TTL 过期标注 `UNKNOWN_EXPIRED`。

---

## 3. Smoke 计划与后续验证提案 (SMOKE_PLAN.json)

配置规范见 [SMOKE_PLAN.json](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-t108-audit-20261013/ops/c2/nevm/ND_REPAIR_LIMIT/SMOKE_PLAN.json)：

### 3.1 预备条件与守则
- **在跑采集器保护**：U26D 当前采集器 PID `3769684` 保持只读运行，在父级正式审查批准前**绝不停止、不切换**。
- **环境硬指标**：U26D 执行须带 `nice -n 10`，内存硬顶 $\le 3\text{GiB}$。

### 3.2 阶段一：可审查 Smoke 命令（试探性小样本）
- **公共调用上限**：$\le 30$ 次调用。
- **执行时间上限**：$\le 10$ 分钟。
- **命令模板**：
  ```bash
  ssh -o BatchMode=yes u00@192.168.1.100 'nice -n 10 python3 /home/u00/mev-research/nevm/ndf/repair_candidate.py --smoke --max-calls 30 --max-time 600'
  ```
- **通过判据**：退出码 0，无任何 4xx/429 报错，时序指标完整记录。

### 3.3 阶段二：充分验证（50 样本目标）与后续验证预算
- **后续验证总预算**：总调用 cap $\le 300$，时间 cap $\le 30$ 分钟。
- **目标样本数**：50 样本（25 `buy_base` + 25 `sell_base`）。
- **通过目标**：实际发布新鲜度比例 $\ge 0.80$（即 50 样本中 $\ge 40$ 例两端年龄均 $\le 2000\text{ms}$）。
- **隔离口径**：旧数据（旧 3649 行）与新修复数据流物理隔离，禁止混淆口径。
- **失败与止线条件**：
  - 若有效新鲜度比例 $< 0.80$，或触发任何 4xx 限制，或到达总截止时间 **2026-10-14T04:05:40Z**，立即停止，明确标定 `PARTIAL` 并建议关停，严禁重新开辟新探索线。
