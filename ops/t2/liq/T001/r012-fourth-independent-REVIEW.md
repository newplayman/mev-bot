[BLOCKED] R012 第四次独立代码审查；离线 fake/mock，不代表 live READY。
审查基线：c990ce161af7351cd4d81d58723f6e33ff0d7877；变更前冻结：3745763aa55b6d54928b53108c7fed0d2f181522。
runner SHA256：d87407a41ea29b2cf635ddc6f2afeafb7d3a8df976de4efd1bc47460994259e2。
限定命令：pytest -q -p no:cacheprovider tests/test_r011_send_prepare.py tests/test_r011_send_hardening.py tests/test_r011_send_independent_review.py tests/test_r012_recovery_invariants.py tests/test_r012_bm_requirements.py。
结果：59 passed；stdout /Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-fourth-suite-20261009T171517Z.txt，SHA256 89c61a64bf96fcc22e52b45d6d186f2699061b37be69699d26b9559c914ff457。
B1 PASS — r011_send_prepare.py:637-657,941-949；test_b1_estimated_gas_margin_is_bounded_and_receipt_accounts_l1。
B2 PASS — r011_send_prepare.py:818-830,854-960；test_b2_ambiguous_send_error_checks_both_known_hashes_and_keeps_reservation：双hash查canonical，UNKNOWN保reservation；结算后停机，LOSS_ACK限窄白名单。
B3 PASS — r011_send_prepare.py:535-548,801-804；test_b3_canonical_host_port_conflict_rejected、test_b3_limiter_wait_invalidates_pair_before_either_broadcast。
B4 PASS — r011_send_prepare.py:39-98,697-714；test_b4_intent_and_signed_only_journal_stays_reserved_until_settled、test_b4_route_samples_count_every_participating_route_across_runs。
B5 PASS — r011_send_prepare.py:465-510,1018-1038；test_b5_preflight_checks_only_read_metadata_and_never_loads_key；仅离线覆盖。
M1 FAIL — r011_send_prepare.py:186-228；resolver卡住时每次调用返回后仍遗留daemon worker，重复超时累积线程。
M1反例：8个fake域名、resolver永久Event.wait、deadline 15ms，8次调用后8个resolver daemon存活；artifact SHA256 0ebf3d02fa083e7b24a1a6285c32b998a1594b8876880eb84a150947fa0f20b8。
释放已超时fake resolver后，worker结束且connect计数0；artifact /Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-fourth-dns-no-connect-after-deadline-20261009T171650Z.txt SHA256 2baaadc5ae13af5c4c260626edb48528869a9a78c744ed4eb37e1dc7f4111a00；资源泄漏仍使M1不通过。
M2 PASS — r011_send_prepare.py:461-468,668-674；test_m2_key_text_validation_is_strict_and_redacted；审查未打开key文件。
M3 PASS — r011_send_prepare.py:887-915；test_m3_missing_required_receipt_fields_are_gate_errors；缺schema受控UNKNOWN并留journal。
对照3745763：测试变更无删除（hardening +2/-1为断言改强；recovery +46/-5），新增3项；限定suite实际59项，旧56项保留。
HEAD提交后干净；仅提交此审查报告。未访问HTTP/RPC/feed/WSS/SSH、真实key或live入口；M1阻断独立PASS与后续推进。
