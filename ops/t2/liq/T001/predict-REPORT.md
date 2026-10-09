[DONE] L1 predictor Luna 修复交付（离线；2026-10-09）

- 分支/工作树：`liq/l1-predict` / `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-predict`
- commit：`0598df5f8e623aa6cf476547e2f35a1d576e26c2` (`fix(liq-predict): bound forecasts to audited oracle points`)
- 提交后状态：`git status --short --branch` 输出仅 `## liq/l1-predict`；clean。
- 变更：`bot/liq_wsnet/predict.py`、`bot/liq_wsnet/fixtures.py`、`tests/test_liq_wsnet_predict.py`。
- 第一次拒绝的虚假 11/11、Bm1 后见数据、伪 hash/硬编码历史输入仍明确标为 `REJECTED_PREVIOUS_METRICS`；不再称历史准确率或 frozen 证伪。
- 第二次拒绝遗留的末点冻结外推、未绑定 future_points、hash 格式冒充链上验证、空/不完整 m600 误收已修：曲线外价格为 UNKNOWN；按每段搜首次翻转；未来点须绑定输入块/hash/ts、override 请求及 provenance；m600 完整性、块号/时间/引用来源严格检查。
- 无完整覆盖时输出 `NO_PREDICTION`，不报 `safe_in_horizon`；单点缺失/无效显式带局部不确定。T8 `top[]` 兼容通过。
- 价格点的 provenance 仅为可审计输入记录，不等于链上真实性；哈希检查只验证格式/占位模式；回放入口最多返回 `STRUCTURE_VALID_ONLY_NOT_CHAIN_VERIFIED` / `NOT_RUN`。
- repay/seize 原始量明确以 loan/collateral token base units 表示；移除无依据的 repay 推荐量；LIF 按 Morpho 公式及当前 LLTV 计算（本地公式出处 `tools/morpho_liquidation_census.py:183-184`）。
- 测试命令：`export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq" TMPDIR="/Volumes/My Passport/Local-Migrations/codex-t2/tmp" PYTHONDONTWRITEBYTECODE=1 && pytest -p no:cacheprovider -v tests/test_liq_wsnet_predict.py`
- 实际结果：17 passed，exit code 0。测试包括 `test_non_monotonic_curve_scans_each_segment_for_first_flip`、`test_missing_future_curve_never_reports_safe_horizon`、`test_unbound_future_point_forces_no_prediction`、m600 空/结构准入、hash 非链上认证、T8 schema、integer Taylor。
- 原始 stdout/stderr + exit code：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-predict-luna-pytest-final-v3.log`；SHA-256 `ebeb55c6c49267c489f55a65b2d1fb6d536423e15a14c4111e51821e93609785`。
- commit 文件 SHA-256：predict.py `ce75ebcf5cea35465208cfae3c7d106c89af3a025c2cb40b52e45fcb2df40c6e`；fixtures.py `af51e2259893be569b67914f7c27bdd1a1993f4eb9eb71c720aef381266f051c`；test `a6de00b98ffa470b1cd7c657ea8676f6e851cda515c76260c0e7c88892198aaf`。
- `git diff --check` 通过。全程离线；RPC、SSH、feed、历史链上回放均 `NOT_RUN`；未读取密钥、未广播。
- 剩余限制：`price_at_S0` / `price_at_S0_minus_1` 快照锚点仍由调用端提供；需要来源真实性或历史预测精度结论时，必须另行取得可核验链上数据与独立验证，当前没有此类证据。
