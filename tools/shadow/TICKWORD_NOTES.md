# local2 V3/V4 报价跨 tickBitmap 字边界拆步 (R20-TICKWORD & Fix1)

## 背景与事实
在 Uniswap V3 与 V4 链上实现（`UniswapV3Pool.sol` 与 `Pool.sol`）中，swap 循环每次最多前进至 `nextInitializedTickWithinOneWord` 所返回的目标 tick。
当当前字（涵盖 256 个 tickSpacing）内无已初始化 tick 时，链上会停在当前字的边界（`word_pos * 256 * tickSpacing` 或 `(word_pos * 256 + 255) * tickSpacing`）进行整步 `computeSwapStep` 计算并扣除取整损耗，然后重算 tick 进入下一个字。
此前 `tools/shadow/local_quote.py` 直接跳到 `sorted_ticks` 中的下一个已初始化 tick，跳过了这些无初始化 tick 的中间字边界，导致大额跨字报价偏乐观 1e-11~2e-9（如 0x14f8cf4721…、0x0777c97a8c…）。

## Fix1 变更与复审修复 (REQUEST_CHANGES)
1. **F1 (MAJOR) 生产形态 V3 tickSpacing 来源修复与 fail-closed**:
   - 生产环境中 `data/pool_registry.json` 与 watchlist 的 V3 行从不带 `tickSpacing`（V3 494 项全无），真实 `tickSpacing` 由 bootstrap 从链上读取并保存在 `window.tick_spacing`。
   - `tools/shadow/local_quote.py`: `_quote_one_leg` 修改为优先取 `getattr(window, "tick_spacing", 0)`，再退回 `pool_meta.get("tickSpacing")`。若最终仍无法确定真实 `tick_spacing` 且开启 `word_boundary_steps=True`，立即执行 **fail-closed**（返回 `INVALID_TICK_SPACING`），严禁静默默认 fallback 为 1。
   - `quote_leg_v3_v4` 内部在 `word_boundary_steps=True` 时亦校验 `tick_spacing > 0`，否则 fail-closed。
2. **F2 prescreen/audit estimate 透传补齐**:
   - `tools/shadow/pipeline.py:5324`: `_prescreen_estimate_impl` 调用 `local_prescreen_estimate` 处补传 `word_boundary_steps=(self.config.local2_word_boundary_steps == "on")`。
3. **F3 迁移等价检查脚本并规范仓库结构**:
   - 从仓库根目录 `git rm equiv_harness.py`。
   - 新增 `tools/shadow/equiv_check_tickword.py`，支持 `--base` 与 `--tip` 参数，对 4 组 tickSpacing {1, 10, 60, 200} 各跑 20000 例（共 80000 例）生成 sha256 校验，验证 off 模式与显式 `word_boundary_steps=False` 下与基线 e430a2c 逐字节 0 差异。
4. **F4 独立参考与对抗变异测试完备性**:
   - 移植复审目录中的独立参考实现到 `tools/shadow/refswap.py`（基于 Solidity 0.8 / v3-core 1.0 的 TickMath 魔数阶梯、SqrtPriceMath、SwapMath 及真实 TickBitmap 位运算），与 `amm_math` 完全独立解耦。
   - 将对抗变异扩展至 `tools/shadow/mutation_check_tickword.py`（包含 K1..K17 及 M1..M7 共 26 个有效变异体，排除并注明 K4/K5 MIN/MAX 夹取类等价变异体），全部 26/26 KILLED。
5. **F5 off 模式严格隔离 tick_spacing**:
   - `local_quote.py:210`: `ts = int(tick_spacing)` 仅在 `if word_boundary_steps:` 分支内执行，off 模式下完全不触碰该参数（传入 None 也不会抛出异常）。
6. **INFO 模式提示告警**:
   - 在 `--quote-mode rpc` 下若开启 `--local2-word-boundary-steps on`，在 runner 启动与 `SignalPipeline` 实例化时向 stderr / logger 告警一次，提示该开关仅对 local2 生效。

## 验证结论
- `python3 -m pytest -q -p no:cacheprovider tools`: 全量通过。
- `python3 -m tools.shadow.mutation_check_tickword --jobs 3`: 26 mutants 全部 KILLED。
- `python3 -m tools.shadow.mutation_check_onchain_fee --jobs 3`: 20 mutants 全部 KILLED。
- `python3 -m tools.live.mutation_check_engine --jobs 3`: 125 mutants 全部 KILLED。
- `tools/shadow/equiv_check_tickword.py --base <base> --tip <tip>`: 0 差异。
- `tools/shadow/equiv_check_onchain_fee.py`: 0 差异。
- 独立参考随机与边界对照：on 模式 0 mismatch。
