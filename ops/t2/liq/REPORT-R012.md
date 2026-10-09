[BLOCKED] R012高档返修已冻结；作者56限定测试及父2项抽查通过，新独立luna复审中。
实现 commit：65941316fd54a4c555c52e21de6af0dec4a5f0ec（英文）；报告随独立文档提交。
B1：test_b1_estimated_gas_margin_is_bounded_and_receipt_accounts_l1 — 65941316。
B2：test_b2_only_explicit_deduplication_errors_are_loss_ack；test_b2_ambiguous_and_unlisted_errors_remain_unknown — 65941316。
B3：test_b3_canonical_host_port_conflict_rejected；test_b3_limiter_wait_invalidates_pair_before_either_broadcast — 65941316。
B4：test_b4_parent_gap_fixture_remains_unresolved_on_reopen；test_b4_route_samples_count_every_participating_route_across_runs；test_b4_intent_and_signed_only_journal_stays_reserved_until_settled — 65941316。
B4 canonical 收尾反例：test_post_send_route_exception_still_canonical_settles_and_excludes_sample — 65941316。
B5：test_b5_preflight_checks_only_read_metadata_and_never_loads_key；test_b5_chain_identity_does_not_claim_send_capability — 65941316。
M1：test_m1_persistent_https_reuse_metadata_is_call_thread_local；test_m1_same_http_connection_with_replaced_socket_is_not_reuse；test_m1_parallel_routes_keep_connection_metadata_on_their_call_threads — 65941316。
M2：test_m2_key_text_validation_is_strict_and_redacted — 65941316。
M3：test_m3_missing_required_receipt_fields_are_gate_errors；test_missing_receipt_block_hash_is_controlled_unknown_with_journal — 65941316。
限定五模块：56 passed in 2.48s；stdout `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-luna-pytest.stdout`，SHA256 `2a10c0591b4cef9fe1e67d4743313f6c1edfb55586e34f7be5ac339de0ea9656`。
runner SHA256 `24427ec1a4892ef4d9b8a33fea50a7abb00206f898d1d40a570e8a08ed77a15a`；基线 runner SHA256 为用户给定 `d5f0caab…186c14`；`git diff --check` 通过。
B4：INTENT/SIGNED/PENDING 等未 SETTLED 状态保持 nonce fail-closed；预留写入每条意图，unique (run,nonce,route) 计算参与数。flush fail 仍零广播。
INVALID 若已越过 send barrier，等待 canonical receipt；已知 hash 保留 winner/spend/SETTLED，并从胜负样本剔除。未确认回执保留 UNKNOWN/nonce/预算。
未访问 HTTP/RPC/feed/WSS/SSH、未开真实 key/API 文件、未做 preflight；全套只用本地 fake 与临时内存 signer；未产生现场 READY 或用户 live 命令。现场状态 UNKNOWN。
父实际核HEAD3745763a clean/runner SHA及两项recovery invariants：2 passed in 0.17s，尚未合入代码。
新独立CLI luna-medium PID9038/session42048，liq/r012-audit-final；T001/R012-AUDIT-FINAL-SPEC.md，≤15min，逐条B/M复核。
本项未做现场preflight/真钥签名/网络，未生成用户live命令；R015 C2/L1冻结不重跑。
