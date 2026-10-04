# final9 预集成说明 (FINAL9_INTEGRATION_NOTES.md)

## 1. 集成目标与基线
- **基线 Commit**: `e430a2c` (`origin/r20/engine-final8`)
- **集成分支**: `r20/engine-final9`
- **设计原则**:
  1. 所有新增开关默认关闭时，与基线 `e430a2c` 逐字节完全等价；
  2. 每个特性分支开关开启时，其行为与原特性分支逻辑完全一致；
  3. 保留所有分支的新增参数、配置字段、CLI 参数透传与单测，无任何丢失。

---

## 2. 合并分支清单与 Tip

| 序号 | 分支名称 | Commit SHA | 特性描述 |
|:---|:---|:---|:---|
| 1 | `origin/r20/hook-models` | `8354e43b6f1417bf45c224b06849f262898e918c` | D 类 hook 精确建模；live `--allow-modeled-hook-dynfee` |
| 2 | `origin/r20/slipstream-fee` | `4b1fa9d9cd27bfa0cc12eac348d6c1ef0f432b34` | `--slipstream-dynfee-factories` Slipstream 动态费率计算与回退 |
| 3 | `origin/r20/latency2` | `73a3556c7d144ec79e2a7c7898799f6b2e53e218` | `--gas-price-stale-ok-s` 热路径延迟优化与 await-head 优化 |
| 4 | `origin/r20/persistence-filter` | `f7976d59bb4ceba106c1e38632d5ddacc35e01dc` | `--pair-persistence-file` 交易对历史持久性过滤 |
| 5 | `origin/r20/spend-settle` | `ab46c1a1b45cfd9ec6ee232ad10b9ab9fa34c298` | `--spend-cap-settle-actual` 按 receipt 实际消耗结算 spend cap |
| 6 | `origin/r20/tickword-fix` | `8dfc3714d82c2fcbc77962e191eaf670c4c07820` | `--local2-word-boundary-steps` V3/V4 tickBitmap 字边界拆步 |

---

## 3. 冲突文件与解决方式摘要

### 步骤 1: `origin/r20/hook-models`
- **冲突文件**: 无冲突，自动合并。

### 步骤 2: `origin/r20/slipstream-fee`
- **冲突文件**:
  - `tools/shadow/pipeline.py`:
    - `PipelineConfig`: 同时保留 hook-models 字段（`v4_hook_models`, `hook_model_registry`, `v4_hook_model_refresh_s`）与 slipstream-fee 字段（`slipstream_dynfee_factories`, `slipstream_dynfee_fallback_getfee`）。
    - 辅助方法: 同时保留 `refresh_hook_models` 和 `_is_slipstream_pool` 等辅助函数。
    - 统计汇总: 同时保留 `summary["hook_pools_enabled"]` 与 `summary["slipstream_pools_tracked"]`。
    - 信号评估: 同时保留 hook dynamic fee override 与 slipstream 费率计算逻辑。
  - `tools/shadow/runner.py`:
    - 参数校验: 同时保留 `--v4-hook-model-refresh-s` 校验与 `--slipstream-dynfee-fallback-getfee` / `--slipstream-dynfee-factories` 校验。

### 步骤 3: `origin/r20/latency2`
- **冲突文件**:
  - `tools/live/live_runner.py`:
    - `LiveRunnerConfig` & `config_from_args`: 同时保留 hook-models 参数与 latency2 的 `gas_price_stale_ok_s` 参数。
  - `tools/live/test_engine.py`:
    - `BASE_LIVE_OPTIONS`: 同时保留 `"--allow-modeled-hook-dynfee"`, `"--v4-hook-models"` 与 `"--gas-price-stale-ok-s"`。

### 步骤 4: `origin/r20/persistence-filter`
- **冲突文件**: 无冲突，自动合并。引入了 `equiv_harness.py` 与 `tools/persistence_table.py`。

### 步骤 5: `origin/r20/spend-settle`
- **冲突文件**:
  - `tools/live/live_runner.py`:
    - `LiveRunnerConfig`, `add_live_runner_args`, `config_from_args`: 同时保留前面合入的 live 选项与 `--spend-cap-settle-actual`。
  - `tools/live/test_engine.py`:
    - `BASE_LIVE_OPTIONS`: 保留所有已集成选项，加入 `"--spend-cap-settle-actual"`。

### 步骤 6: `origin/r20/tickword-fix`
- **冲突文件**:
  - `equiv_harness.py`:
    - 两分支均创建了该工具。采用功能最全的检查路径版本，支持 `--flags off` 与 `--flags on`，并对 live_runner CLI help 进行精确等价性校验（允许合入特性的新参数扩展）。

---

## 4. 新增开关清单 (Name / Default / Action)

### Shadow 管线开关
1. **`--v4-hook-models`**
   - 默认值: `""` (内部 `frozenset()`)
   - 作用: 逗号分隔的 Class-D modeled hook 地址列表。开启后在 Shadow 管线中针对此类池子计算闭式有效成本模型。
2. **`--v4-hook-model-refresh-s`**
   - 默认值: `300.0`
   - 作用: 周期性拉取链上 hook 状态的间隔时间（秒）。
3. **`--slipstream-dynfee-factories`**
   - 默认值: `""` (内部 `frozenset()`)
   - 作用: 识别由指定 factory 部署的 Slipstream 动态费率池，并跟踪时间线计算动态费率。
4. **`--slipstream-dynfee-fallback-getfee`**
   - 默认值: `"off"`
   - 作用: 当本地 timeline 无法计算时，是否通过同步 eth_call 获取动态费率（live 模式下被禁止使用）。
5. **`--pair-persistence-file`**
   - 默认值: `None`
   - 作用: 指定交易对持久性统计表文件路径（jsonl.gz）。
6. **`--min-pair-persist-p50-blocks`**
   - 默认值: `0.0`
   - 作用: 过滤掉中位数存活区块数低于该阈值的短暂瞬态套利对。
7. **`--max-pair-close-le1-frac`**
   - 默认值: `1.0`
   - 作用: 过滤掉在 1 个区块内关闭的比例高于此阈值的套利对。
8. **`--pair-persist-unknown`**
   - 默认值: `"allow"`
   - 作用: 对持久性表中缺失或数据不足的交易对的处理策略（"allow" 或 "drop"）。
9. **`--local2-word-boundary-steps`**
   - 默认值: `"off"`
   - 作用: 在 local2 报价计算中，跨越 tickBitmap 256 位字边界时是否切分子步骤，与链上 swap 逐 wei 等价。

### Live 引擎 / 执行开关
10. **`--allow-modeled-hook-dynfee`**
    - 默认值: `"off"`
    - 作用: 允许 V4 动态费率池（flag 0x800000）通过 HookGate 签发订单，前提是该 hook 已建模且处于 trusted 状态。
11. **`--gas-price-stale-ok-s`**
    - 默认值: `0.0`
    - 作用: 在发单热路径上复用不超过此窗口（秒）的缓存 gas price，减少同步 RPC 耗时。
12. **`--spend-cap-settle-actual`**
    - 默认值: `"off"`
    - 作用: 收到交易 receipt 后，按实际 `gasUsed * effectiveGasPrice` 结算会话 spend cap，将预估上限中未使用的额度释放回预算。
