# final9-rc1 集成说明 (FINAL9_INTEGRATION_NOTES.md)

> 状态：final9-rc1 = 预集成版 `b308776`（已验收）+ 复审修复叠加：persistence-filter fix2 / spend-settle fix2 / slipstream-fee fix3+fix4 / tickword-fix fix1+fix2 / latency2 fix2。
> 本文件取代预集成版说明；预集成阶段的冲突解决记录保留在 §3.3。

## 1. 集成目标与基线
- **基线 Commit**: `e430a2c` (`origin/r20/engine-final8`)
- **集成分支**: `r20/engine-final9`（预集成 tip `b308776` -> rc1）
- **设计原则**:
  1. 所有新增开关默认关闭时，与基线 `e430a2c` 行为等价（§6 为实测证据）；
  2. 每个特性分支开关开启时，其行为与原特性分支逻辑一致；
  3. 保留所有分支的新增参数、配置字段、CLI 参数透传与单测，无任何丢失。

---

## 2. 合并分支清单与 Tip（rc1）

| 序号 | 分支 | rc1 实际合入的 Tip | 特性 | 相对预集成的变化 |
|:---|:---|:---|:---|:---|
| 1 | `origin/r20/hook-models` | `8354e43b6f1417bf45c224b06849f262898e918c` | D 类 hook 精确建模；`--allow-modeled-hook-dynfee` | 无变化 |
| 2 | `origin/r20/slipstream-fee` | `bd8645dbd689d116ce4abc159c204be209623991` | `--slipstream-dynfee-factories` Slipstream 动态费率 | fix3 (d23fd01)：N1 基础费 fail-closed、N4 swapFeeModule 核对、N2 安装前缓冲；fix4 (bd8645d)：N5-r4 缓冲溢出 fail-closed、变异 F9-F18、stats_summary 导出 |
| 3 | `origin/r20/latency2` | `8ba945b1cbdb6a0fe482fcdf1c9858b59a77681d` | `--gas-price-stale-ok-s`、await-head 优化 | fix1 (73a3556，预集成已含) -> fix2 (8ba945b)：await-head 循环 provider 检查、sync 刷新用请求时刻时间戳、独立 sync-gas transport |
| 4 | `origin/r20/persistence-filter` | `424c52273de36e86791d289be5537ae9f935f932` | `--pair-persistence-file` 交易对历史持久性过滤 | fix2：无阈值拒绝启动、表项形状校验、`_meta` 元数据、`--pair-persistence-max-age-hours` |
| 5 | `origin/r20/spend-settle` | `5933e0c90722bc8fd3dbb44d50199323bba65d02` | `--spend-cap-settle-actual` 按 receipt 实际消耗结算 spend cap | fix2：off 模式 gas 校验漂移修复、复审 witness/变异、崩溃矩阵 |
| 6 | `origin/r20/tickword-fix` | `4d74e06e937614a94d2066653d8feddca9307aed` | `--local2-word-boundary-steps` V3/V4 tickBitmap 字边界拆步 | fix1+fix2：V3 tick_spacing 取窗口值、prescreen 透传、`equiv_check_tickword` 子进程隔离、tickword 分支删除根目录 `equiv_harness.py`（§3.2 决议保留） |

rc1 叠加提交（均 `--no-ff`，按序）：
1. `80631de` Merge persistence-filter (424c522)
2. `c4ca944` Merge spend-settle (5933e0c)
3. `9d88501` Merge slipstream-fee —— **提交信息写 d23fd01，实际合入其后继 bd8645d（fix3+fix4）**；`git merge-base --is-ancestor bd8645d HEAD` 为真，已核实
4. `22de93b` Merge tickword-fix (4d74e06)
5. `8624d22`（hash 以 `git log` 为准）Merge latency2 (8ba945b)
6. 交叉测试提交、m11 变异 pattern 适配提交、本说明文档提交（见 `git log`）

---

## 3. 冲突文件与解决方式摘要

### 3.1 rc1 阶段（本轮）
对每个合并，用 `git merge-tree --write-tree <父1> <父2>` 重算自动合并树，与合并提交树 `git diff`：

| 合并 | 冲突 | 解决 / 复核 |
|:---|:---|:---|
| persistence-filter 424c522 | 无 | 自动合并；合并树 == 自动合并树（diff 为空） |
| spend-settle 5933e0c | 无 | 同上 |
| slipstream-fee bd8645d | 无 | 同上（`pipeline.py` / `local_state.py` 的 fix3/fix4 新增块与预集成已有的 hook-models / persistence 字段并存，无丢失） |
| tickword-fix 4d74e06 | `equiv_harness.py`（modify/delete） | **保留 final9 版本**（§3.2）；其余文件自动合并，合并树与自动合并树 diff 仅此一文件 |
| latency2 8ba945b | 无 | 自动合并 `tools/live/live_runner.py`（+54/-4）：await-head 循环 provider 检查、sync 刷新 `t_req` 时间戳（只接受更新的时间戳）、独立 sync-gas transport、`--max-fee-multiplier` 有限数校验、`--gas-price-stale-ok-s` help 文案（0 或 3-15） |

结论：没有需要人工取舍的特性代码冲突，两边特性均保留；唯一的人工决定是 `equiv_harness.py`。

### 3.2 根目录 `equiv_harness.py` 决议
- tickword-fix 分支删除了根目录 `equiv_harness.py`（其 fix2 用 `tools/shadow/equiv_check_tickword.py` 取代）。
- final9 预集成版 `equiv_harness.py` 承担：watchlist 等价（`exclude_hooked_v4` off/on sha256）、调用 `tools/shadow/equiv_check_onchain_fee.py` 做 shadow 订阅/引导/订单/summary 键等价、`live_runner.py --help` 差异（仅允许新开关）。其它分支验收仍在用它。
- **决议：保留 final9 版本**，与预集成 `b308776` 逐字节一致。tickword 等价另由 `tools/shadow/equiv_check_tickword.py --base --tip` 独立覆盖，二者互补。
- 记录（不修）：该脚本 `live_runner --help` 的 `allowed_new_options` 白名单只含 4 项（`--allow-modeled-hook-dynfee` / `--v4-hook-models` / `--gas-price-stale-ok-s` / `--spend-cap-settle-actual`），恰好等于 live_runner 实际新增的 4 个参数；日后若再给 live_runner 加参数需同步白名单。

### 3.3 预集成阶段（`b308776` 及之前，备查）
- hook-models：无冲突。
- slipstream-fee：`tools/shadow/pipeline.py`（`PipelineConfig`/辅助方法/统计汇总/信号评估同时保留 hook-models 与 slipstream 两组内容）、`tools/shadow/runner.py`（两组参数校验并存）。
- latency2：`tools/live/live_runner.py`（`LiveRunnerConfig` & `config_from_args` 并存 hook-models 参数与 `gas_price_stale_ok_s`）、`tools/live/test_engine.py`（`BASE_LIVE_OPTIONS` 并存）。
- persistence-filter：无冲突；引入 `equiv_harness.py` 与 `tools/persistence_table.py`。
- spend-settle：`tools/live/live_runner.py`、`tools/live/test_engine.py`（并存 `--spend-cap-settle-actual`）。
- tickword-fix：`equiv_harness.py`（采用功能最全版本，支持 `--flags off|on`）。
- 预集成阶段另有两条变异 pattern 适配 `fc59790`（guard_gate G14）、`b308776`（hook_models M22），已在上一轮验收，本轮未再改动。

---

## 4. 变异 pattern 适配清单（rc1，主脑请逐条核对）

rc1 合并后 `ls tools/*/mutation_check_*.py` 共 23 个脚本全部运行（支持 `--jobs` 的均用 `--jobs 3`），**仅 1 条需要适配**：

| 脚本 / 变异 | 原 pattern（被替换的源码行） | 新 pattern | 理由 |
|:---|:---|:---|:---|
| `tools/live/mutation_check_live_review.py` m11（"runner: a max-fee multiplier below 1.0 is accepted"） | `    if not (cfg.gas_limit_multiplier >= 1.0) or not (cfg.max_fee_multiplier >= 1.0):` | `    elif not (cfg.gas_limit_multiplier >= 1.0) or not (cfg.max_fee_multiplier >= 1.0):` | latency2 fix2 在 `validate_config` 该条件前新增了 `if isinstance(max_fee_multiplier, bool) or not finite: problems.append(...)`，原 `if` 变成 `elif`，源码行首关键字改变导致 "pattern occurs 0x" -> INVALID。**替换文本同样只把 `>= 1.0` 改成 `> 0.0`，变异语义（放宽 max_fee 下限）完全不变**；适配后 m11 被 `test_fee_and_gas_multipliers_below_one_are_refused[0.9]` 杀死。 |

其余全部变异 pattern 未改动，无 invalid、无存活。

---

## 5. 新增开关清单（相对基线 e430a2c；均已在 `python3 -m tools.live.engine --help` 核实存在）

### Shadow / 管线（engine 与 shadow runner 均透传）
| 开关 | 默认 | 作用 | 建议首个 window |
|:---|:---|:---|:---|
| `--pair-persistence-file PATH` | 无 | 交易对历史持久性表（`tools/persistence_table.py` 产出的 **JSON**，新格式为 `{"_meta":{...},"pairs":{...}}`，兼容旧的扁平 dict） | **启用**（`<表>`） |
| `--min-pair-persist-p50-blocks` | 0（关） | 过滤 p50 存活区块数低于阈值的对 | 不设 |
| `--max-pair-close-le1-frac` | 1.0（关） | 过滤 <=1 块内关闭比例高于阈值的对（>阈值才丢） | **0.10** |
| `--pair-persist-unknown {allow,drop}` | allow | 表中缺失/样本不足的对：放行或丢弃 | **allow** |
| `--pair-persistence-max-age-hours` | 0.0（关） | 表 `_meta.generated_at_utc` 超龄则拒绝启动 | 可选；见 §7 注意事项 3 |
| `--local2-word-boundary-steps {off,on}` | off | local2 报价按 tickBitmap 256 位字边界拆步（只影响 local2 报价与 local prescreen；`quote_mode=rpc` 下开启会告警） | off |
| `--slipstream-dynfee-factories` | 空 | 指定 Aerodrome Slipstream factory 的动态费率池 | 不设 |
| `--slipstream-dynfee-fallback-getfee {on,off}` | off | 观测不足时 1 次 `getFee` eth_call 兜底（live 下禁用） | off |
| `--v4-hook-models` | 空 | 逗号分隔的 modeled Class-D V4 hook 地址 | 不设 |
| `--v4-hook-model-refresh-s` | 300.0（30–3600） | hook 模型刷新周期 | 默认 |

### Live 引擎 / 执行
| 开关 | 默认 | 作用 | 建议首个 window |
|:---|:---|:---|:---|
| `--spend-cap-settle-actual {off,on}` | off | receipt 到达后按 `gasUsed*effectiveGasPrice` 结算 spend cap（未解决 receipt 保持最坏值，fail-closed） | **on** |
| `--gas-price-stale-ok-s` | 0（关） | 热路径可复用不超过该龄（秒）的缓存 gas price；**合法值 0 或 3–15，且要求 `--max-fee-multiplier >= 1.5`（默认 2.0，满足）** | **3** |
| `--allow-modeled-hook-dynfee {off,on}` | off | 允许 modeled 且 trusted hook 的 V4 动态费率池（0x800000）通过 HookGate | off |

### 建议首个 window 参数核实
建议：`--pair-persistence-file <表> --max-pair-close-le1-frac 0.10 --pair-persist-unknown allow --spend-cap-settle-actual on --gas-price-stale-ok-s 3`，其余新开关保持默认关闭。核实（实测，非转述）：
- 5 个参数名均在 engine `--help` 中存在，选项集合合法：`--pair-persist-unknown` 取值 `{allow,drop}` 含 `allow`；`--spend-cap-settle-actual` 取值 `{off,on}` 含 `on`。
- `--max-pair-close-le1-frac 0.10` 在 [0,1] 内，且构成"有效阈值"，因此带 `--pair-persistence-file` 不会触发"文件无阈值拒绝启动"。**只写 `--pair-persistence-file` 加 `--pair-persist-unknown allow` 会被拒绝启动**（`provided without active threshold`）。
- `--gas-price-stale-ok-s 3` 为合法下限；1、2、16 均被 `validate_config` 拒绝；与默认 `--max-fee-multiplier 2.0` 同时满足联合校验。
- 用 engine parser 解析该参数组合 + `validate_persistence_args` 通过；该组合同时存在于 `tools/live/test_final9_cross.py` 的 rc1 交叉用例中。

---

## 6. 验证记录（rc1 tip，实测）

### 6.1 全量测试
`python3 -m pytest -q -p no:cacheprovider tools --deselect tools/test_check_no_synthetic.py`：
`3901 passed, 11 deselected, 1 xfailed, 3 warnings in 169.40s`
（`tools/test_check_no_synthetic.py` 在本工作树（有 .git）单独跑：`11 passed`；仅在无 .git 的解压树中属环境性失败。）

### 6.2 变异检查（`ls tools/*/mutation_check_*.py`，23 个，全 100% KILLED）
| 脚本 | 结果 |
|:---|:---|
| live/durability | 18 mutants, 18 killed |
| live/engine | 125 mutants, 125 killed |
| live/governor_admin | ALL_MUTANTS_KILLED (killed=17/17) |
| live/guard_gate | 28 mutants, 28 killed |
| live/hook_plan | 16 mutants, 16 killed |
| live/latency2 | 15/15 KILLED |
| live/latency_guardrails | 28 mutants, 28 killed |
| live/latency_trace | 24 mutants, 24 killed |
| live/live_fastpath | 20 mutants, 20 killed |
| live/live_review | 90 mutants, 90 killed（适配 m11 后；适配前 89 killed + m11 INVALID） |
| live/live_runner | survivors/invalid: none（85 个 KILLED 行，无 `--jobs` 参数） |
| live/live_signer | 207 mutants, 207 killed |
| live/live_speed | 51 mutants, 51 killed |
| live/range_guard | 23 mutants, 23 killed |
| live/send_fix | 21 mutants, 21 killed |
| live/spend_settle | 31 mutants, 31 killed |
| shadow/feed_order | 28 mutants, 28 killed |
| shadow/hook_models | 28 mutants, 28 killed |
| shadow/hook_policy | 7 mutants, 7 killed |
| shadow/onchain_fee | 20 mutants, 20 killed |
| shadow/persistence_filter | ALL MUTANTS KILLED |
| shadow/slipstream_fee | 101 mutants, 101 killed |
| shadow/tickword | 28 mutants, 28 killed |

### 6.3 默认关闭等价（e430a2c 解压树 vs rc1 解压树，`git archive` 到 `/private/tmp/f9rc_<随机>/{e430a2c,tip}`）
- `equiv_harness.py --flags off`：watchlist PASS、pipeline scenario & order output PASS、live_runner --help PASS；`Total differences found: 0`，`VERDICT: IDENTICAL`。
- `tools/shadow/equiv_check_onchain_fee.py --base --tip`：`EQUIVALENCE VERIFIED: 0 diff`。
- `tools/shadow/equiv_check_tickword.py --base --tip`：base/tip default/tip explicit-off 三个 sha256 一致（80000 cases），`EQUIVALENCE VERIFIED: 0 diff`。
- 复审员强版 `ops/review_guardgate/equiv_harness.py --flags off`（88 场景，live runner 全字段）+ `compare_equiv.py`：`scenarios: 88; identical in every field: 88; field comparisons: 1496; differing: 0; VERDICT: IDENTICAL`。
- `--help` 差异（engine 与 `live_runner.py`）：按选项块逐块比较，**无删除、无改动**（唯一"改动"是 `--ru-weights-file` help 文案中的解压树路径），仅新增：engine +13 个（上表 13 个开关），`live_runner.py` +4 个（`--gas-price-stale-ok-s`、`--allow-modeled-hook-dynfee`、`--v4-hook-models`、`--spend-cap-settle-actual`）。

### 6.4 交叉测试 `tools/live/test_final9_cross.py`（11 项）
原 6 项保留（其中把 `local2_word_boundary_steps=True` 改成与管线比较语义一致的 `"on"`，见 §7 注意事项 1），新增 4 个用例函数（tickword 一项含 on/off 参数化，共 5 项）：
1. `test_cross_rc1_persistence_no_threshold_rejects_startup_and_validates_entries`：无阈值拒绝启动（附带全部其它新开关）、阈值无文件拒绝、推荐参数组合通过、`_meta` 解析、表项形状非法（字符串数值）在 load / 启动校验 / SignalPipeline 构造三处均拒绝。
2. `test_cross_rc1_slipstream_base_fee_fail_closed_and_persistence_counters_independent`：同一 pipeline 内 slipstream 基础费不可用 fail-closed（`slipstream_base_fee_read_failures==1`，无 tracker）与 persistence 过滤（`signals_dropped_pair_persistence==1`、`PAIR_PERSISTENCE_LOW` 计 1）互不吞计数，且同时出现在 `stats_summary()`。
3. `test_cross_rc1_tickword_on_and_slipstream_dyn_fee_both_effective[on|off]`：同一信号上 slipstream 动态费 2700 pips 生效（`fee_source_cheap=="slipstream_dyn"`）且 `word_boundary_steps` 透传到 `quote_leg_v3_v4`（on=True / off=False）。
4. `test_cross_rc1_spend_settle_on_and_gas_stale_ok_recommended_window`：`--spend-cap-settle-actual on` + `--gas-price-stale-ok-s 3` 同时生效；校验 3 合法、(0,3)/>15/NaN 非法、联合 `max_fee_multiplier>=1.5`；两单各自精确结算为 `gasUsed*effectiveGasPrice`（以单前 spent_upper 为基线的增量，非最坏值）。

---

## 7. 已知问题 / 注意事项（只记录，未修改特性逻辑）
1. 预集成版 `test_final9_cross.py` 以 bool `True` 构造 `PipelineConfig.local2_word_boundary_steps`，而管线用 `== "on"` 判定，bool 真值实际**不会**开启字边界拆步（原用例只检查配置字段，不会暴露）。rc1 已把用例里的值改为 `"on"`；生产只通过 CLI（`off|on` 字符串）进入，无影响。
2. `--gas-price-stale-ok-s > 0` 要求 `--max-fee-multiplier >= 1.5`（默认 2.0）；若运行方显式调低 max-fee-multiplier 须同步考虑。
3. `--pair-persistence-max-age-hours > 0` 时，若表缺少 `_meta.generated_at_utc`（旧格式扁平表），龄检查被静默跳过（`runner.validate_persistence_args` 中 `if gen_utc:`）。首个 window 建议使用新格式表，并确认 `_meta` 存在后再依赖该检查。
4. `9d88501` 合并提交信息仍写 d23fd01，内容实为 bd8645d；以本文 §2 为准。
5. 解压树里 `tools/test_check_no_synthetic.py` 因无 .git 失败属环境性（本工作树 11 passed）。
6. 实盘 `spent_upper` 在首单之前已有非零基线（tax probe 等预先消耗），因此交叉用例按增量断言结算额。
