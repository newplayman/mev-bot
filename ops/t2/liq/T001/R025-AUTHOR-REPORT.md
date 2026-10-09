[DONE] R025 候选返修，待一级审
1. 分支 `liq/r025-round-interval`，基于 `48c84ac9e1c1a8652f747e2b0f83cfd09b44a8a2`；返修已提交，工作树 clean。
2. runner SHA256 `cc904c3e7ce62e1a52349ee8ea41b1acc8e995434c3bd5fc54ca74d0102f971b`；config SHA256 `c2a0ef0ce7f8962854ab2de1ea501e6ee8d3a82f5c81e10ca069b362a7339de2`。
3. 间隔锚上一轮两路实际 `SEND_START` 较晚的 monotonic 秒值；首轮不等待，缺省 0 无额外等待；sleep 后检查 quote freshness。
4. `SEND_START/SEND_END` journal 纳秒与 ACK/LOSS_ACK latency 由同一 clock 样本换算，避免秒/纳秒混算；INVALID end 也沿同一时钟。
5. 发送诊断仅记录根 cause 类名及 HTTP 状态码；不读取异常文本/正文/token；LOSS_ACK 仍只认明确 GateError 文案。
6. 新测：`test_round_interval_anchors_later_send_start_and_zero_is_unthrottled`、`test_loss_ack_latency_uses_send_start_monotonic_nanoseconds`、`test_send_http_error_journals_root_class_and_status_without_text`、`test_send_exception_diagnostics_never_stringify_untrusted_exceptions`、`test_quote_freshness_is_checked_after_round_interval_sleep`、`test_min_round_interval_rejects_invalid_values`。
7. B2 回归：`test_b2_ambiguous_send_error_checks_both_known_hashes_and_keeps_reservation` 与 `test_b2_only_explicit_nonce_dedup_errors_are_loss_ack` 包含于限定套件。
8. 七模块测试：`77 passed in 3.31s`；stdout `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r025-suite-stdout-rework.txt`，SHA256 `b3ee9320d870b8a53f3bf2aac5b67021caa87360d1319f9f3e8a923c4fd82976`。
9. 命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider --basetemp='/Volumes/My Passport/Local-Migrations/codex-t2/tmp/pytest-r025-suite-rework' tests/test_r011_send_prepare.py tests/test_r011_send_hardening.py tests/test_r011_send_independent_review.py tests/test_r012_recovery_invariants.py tests/test_r012_bm_requirements.py tests/test_r012_dns_bounded.py tests/test_r022_send_only.py`。
10. runner+config 相对基线 diff：新增 54 行、删除 18 行；`ops/t2/liq/T001/R025-U0.patch` 是 363 行完整 review bundle（含测试与 pack，不含报告/补丁自身）；core patch 由根单独导出。
11. pack 中候选 SHA 已同步并标注待审；所有验证仅本地 fake/mock，无真实 HTTP/socket、密钥、签名或发送。
12. 现场 BR 限速假设未验证；候选文件待一级审查，通过前不用于运行。
