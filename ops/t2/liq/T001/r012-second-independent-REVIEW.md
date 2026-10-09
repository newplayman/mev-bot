[BLOCKED] R012 独立复审：有两项形式阻断；不构成 live READY。
冻结代码 ee99e1c9829b3e3faf0f3c20c5acee29554d7b6d；runner SHA256 d5f0caabada0b384a7f4b0463f52835b691ff82355ed19c6fb4c8689ab186c14（一致）。
B1 PASS — scripts/liq_wsnet/r011_send_prepare.py:577-594,628-632,774-785；test_b1_estimated_gas_margin_is_bounded_and_receipt_accounts_l1。
B2 PASS — 同文件:318-324,695-705；test_b2_only_explicit_deduplication_errors_are_loss_ack、test_b2_ambiguous_and_unlisted_errors_remain_unknown。
B3 PASS — 同文件:470-481,653-661；test_b3_canonical_host_port_conflict_rejected、test_b3_limiter_wait_invalidates_pair_before_either_broadcast。
B4 FAIL — 同文件:54-67,594,633-649；INTENT/SIGNED/RUN_START 崩溃记录可重开且忽略预留。外置复现：TMPDIR/r012-b4-crash-window/intent-signed-only.jsonl，INTENT+SIGNED 后 reopen=ALLOWED；SHA256 1863eced3d5548045cd098d223f54c1c2305152a9158d5fc618d5c6d45b4a98d。
B5 PASS — 同文件:326-347,898-946；test_b5_preflight_checks_only_read_metadata_and_never_loads_key、test_b5_chain_identity_does_not_claim_send_capability；未实际 preflight。
M1 FAIL — 同文件:249-265 将已存在 HTTPSConnection 当作复用，底层断连可被 http.client 隐式重连而不察；test_m1_persistent_https_reuse_metadata_is_call_thread_local 未测意外重连。
M2 PASS — 同文件:397-404；test_m2_key_text_validation_is_strict_and_redacted。
M3 PASS — 同文件:354-374,738-748；test_m3_missing_required_receipt_fields_are_gate_errors、test_missing_receipt_block_hash_is_controlled_unknown_with_journal。
限定离线四模块：52 passed in 2.71s；旧三模块 44 项全部保留并执行（四模块总数 52）。
pytest stdout SHA256 5b6f0213ea4617290a596e9f25a70430c812a662088fa1c522a83eb06b4d4e83；stdout 在外置 TMPDIR。
复现仅本地 append-only journal，无网络/HTTP/RPC/feed/WSS/SSH、未打开 key/API 文件且未做 endpoint preflight；测试 FakeSigner 会生成临时内存账户并实际执行密码学签名，无用户 key、无广播。
测试命令：python3 -m pytest -q -p no:cacheprovider tests/test_r011_send_prepare.py tests/test_r011_send_independent_review.py tests/test_r011_send_hardening.py tests/test_r012_bm_requirements.py
代码快照未改动；本报告为唯一新增仓库文件。现场配置、端点及 EOA 未检查；不得据代码测试推定现场 READY。
