# REPORT-C010-ALG-ACCEPT-C2（c2-liq 验收 R-044G Algebra 状态初始化修复，最低优先级收尾，2026-10-11T23:1xZ）

结论：**接受（仅"状态初始化"范围）；不部署、未合入 engine 主线**（agy d2d6343d，分支 c2liq/algebra-fix，基于 9c89292f）。
- 改动：`rh_replay/src/window.rs`（Algebra 分支：slot0 失败→`globalState()` 取 sqrtPrice/tick/动态 fee，`tickTable(int16)` 代替 `tickBitmap`、raw tick>>8 寻址，`ticks()` 前 64 B 兼容 V3，独立错误码）、`pipeline.rs` +4、新增 `rh_replay/tests/algebra_tests.rs`。
- 复跑：`cargo test --test algebra_tests` 5 passed（c2 实跑）；agy 报 rh_replay 全部 100 passed 及 rh_quote / rh_engine / rh_hotpath / rh_core 无回归（未逐一复跑，最低优先级）。
- 实测：R-044E 失败样本涉及的 28 个 Algebra 池（watchlist 中 Algebra 共 44）初始化 28/28 成功（家庭节点只读）。
- 未覆盖（与 C012 估的 Algebra 全支持 3–5 人日的差距）：报价数学（动态费率 / 插件）、`algebraSwapCallback` 执行兼容；且 `config/unsupported_v3_variants.toml` 仍把 Algebra factory（0x16494a80… 等）列为 drop——即使合入，engine 也不会用这些池，直到配置与报价 / 执行补齐。
- 按一级 22:16Z：增量仅 +$0.38/窗口，到此收尾，不追加。
