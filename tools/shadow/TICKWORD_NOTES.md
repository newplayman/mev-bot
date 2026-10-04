# local2 V3/V4 报价跨 tickBitmap 字边界拆步 (R20-TICKWORD)

## 背景与事实
在 Uniswap V3 与 V4 链上实现（`UniswapV3Pool.sol` 与 `Pool.sol`）中，swap 循环每次最多前进至 `nextInitializedTickWithinOneWord` 所返回的目标 tick。
当当前字（涵盖 256 个 tickSpacing）内无已初始化 tick 时，链上会停在当前字的边界（`word_pos * 256 * tickSpacing` 或 `(word_pos * 256 + 255) * tickSpacing`）进行整步 `computeSwapStep` 计算并扣除取整损耗，然后重算 tick 进入下一个字。
此前 `tools/shadow/local_quote.py:223-231` 直接跳到 `sorted_ticks` 中的下一个已初始化 tick，跳过了这些无初始化 tick 的中间字边界，导致大额跨字报价偏乐观 1e-11~2e-9（如 0x14f8cf4721…、0x0777c97a8c…）。

## 变更内容
1. **字边界拆步 (`quote_leg_v3_v4`)**:
   - 增加开关 `--local2-word-boundary-steps {off,on}`（默认 off，关闭时逐字节与基线等价）。
   - 开启时：
     - `zero_for_one`: 计算当前字下边界 `word_boundary_tick = (word_pos * 256) * tick_spacing`。若当前字内有已初始化 tick 则走到该 tick（`step_initialized=True`）；否则走到字下边界（`step_initialized=False`）。
     - `not zero_for_one`: 计算当前字上边界 `word_boundary_tick = (word_pos * 256 + 255) * tick_spacing`。若当前字内有已初始化 tick 则走到该 tick（`step_initialized=True`）；否则走到字上边界（`step_initialized=False`）。
     - `curr_liq == 0` 或 `curr_price == next_price` 时，仅在 `step_initialized=True` 时更新 `curr_liq` 并递增 `ticks_crossed`；在未初始化字边界处只推进 `curr_tick`，不增加 `ticks_crossed` 计数，不变更流动性。
     - 循环保护上限自适应增加 `max_words` 步长，防止跨字合法计算触发 cap。
2. **开关与管道透传**:
   - `local_quote.py`: `_quote_one_leg`、`local_quote_two_leg`、`local_quote_signal`、`local_prescreen_estimate` 接收 `word_boundary_steps: bool = False` 并逐级透传。
   - `pipeline.py`: `PipelineConfig.local2_word_boundary_steps`（默认 `"off"`），在 `_execute_local2_estimate_and_order` 与 `local_quote_signal` 处透传。
   - `runner.py`: CLI 增加 `--local2-word-boundary-steps {off,on}` 并传给 `PipelineConfig`。
   - `tools/live/engine.py`: 通过复用 shadow parser 自动继承透传该 CLI 参数。

## 验证与测试
1. **单元测试与参考实现对照 (`tools/shadow/test_tickword.py`)**:
   - 独立实现链上语义参考实现 `ref_next_tick_within_one_word` / `ref_swap`。
   - 构造跨越多个字边界（tickSpacing=1 与 60）的合成池，测试字内有/无初始化 tick 各种情形，对比 `quote_leg_v3_v4` 与参考实现逐 wei 一致（diff=0）。
   - 验证 off 模式与基线逐 wei 等价，并在跨字场景验证 on/off 差异（杀死不拆步与强制常开变异）。
   - 验证流动性更新、边界对齐、方向、字大小等各种变异体。
2. **变异测试 (`tools/shadow/mutation_check_tickword.py`)**:
   - 覆盖 7 个变异体（不拆步、下边界差一、方向反、字大小错、拆步后不更新流动性、off也生效、上边界差一），全部 7/7 KILLED。
3. **等价性保障**:
   - `equiv_harness.py --flags off`：0 diff。
   - `equiv_check_onchain_fee.py`：0 diff。
