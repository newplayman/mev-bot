[DONE] T653 三项定向补丁交付；组件待根级独立 SHA 审查。

ROOT: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/evidence
精确 diff: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/evidence/DIFF-T653.patch SHA256 b8922a2cd4ac2041fb4681c01d90ab6244fb321f0d53edb2c1a411f3881ff65a
MANIFEST: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/evidence/MANIFEST-T653.json SHA256 d950f0d4a7e0094ea94e85524d28306c8cceac56553351e0710b804ca8aa7fc3

## 基线与 SHA
旧源以控制器 BASELINE-SOURCE-SNAPSHOT.json 为唯一基线；复制前 SHA 与冻结值相同。旧 ROOT 原件只读保留。
- token_storage_tracer.js: baseline/copy 66f4017cf8152efb460a6dcc17c24874949b8a4e5675cc8fa2a61435d9c0c105; final 6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f (17366 B).
- remaining5_reader.py: baseline/copy 84e23e1a0cfdc143df81ef2681dc3298f65d24cc6eaf6025b91eff6ebb18cefb; final 1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee (38885 B).
- test_remaining5.py: baseline/copy 476bf579618464e15aa566d4a8e55d61f88d48f2514c88d74336b15c544d67a0; final 003accdbfc34ff965a39dd9ab7872059e8686254c9628246ea0df7780d3b17d8 (50468 B).

## 补丁与证据行
- `token_storage_tracer.js:108-138,242`：限定三 token storage + selector 70a08231；exit 读取官方 getOutput.length，仅无错且 32B 编码；错误/短/长为 UNKNOWN，不复制长输出。DELEGATECALL 只关联 storage、不双计；祖先 rollback/fault 使返回与 rollback UNKNOWN。worst-view 深拷贝并预留字段，保持 88,000B/128KiB 硬帽。测试：`test_remaining5.py:119-130,502-543`（JS API 与真实 61 帧）。原专项路径 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t640-same-author-directed-closeout-20261016T225217Z/evidence/test_remaining5.py` SHA `476bf579618464e15aa566d4a8e55d61f88d48f2514c88d74336b15c544d67a0`；T653 测试 SHA `003accdbfc34ff965a39dd9ab7872059e8686254c9628246ea0df7780d3b17d8`。
- `remaining5_reader.py:376-437,671-698`：区分 transport 调用与实际网络字节；拒绝仅在 transport 未调用时 false，调用后的网络/字节未知如实 UNKNOWN；异常带原错误、attempt 状态及 carry 路径/读回。成功 carry_end 锁内读回。测试：同一原专项测试路径/SHA；`test_remaining5.py:338-360,397-421,611-626`（partial、拒绝、health、正式异常状态）。
- `remaining5_reader.py:376-437`：成功 carry_end 用锁内真实 journal 重读。测试：原专项测试路径/SHA；`test_remaining5.py:315-360,577-610`（五请求逐字段 carry、27+5封顶32、第33拒绝、正式成功/partial 不重跑）。夹具只读，测试输出写入专用 TMPDIR。

## 原件、请求与边界
- 实际 61 帧原件 SHA 914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631，CALL18/STATICCALL24/DELEGATE19。真实树 + 独立合成 getOutput fixture：61帧、32B观察 17、delegate storage关联 12、包装/保留 46979B、峰值预留 48317B、未截断。合成值不是链上输出/opcode 证据。压力回归118事件后截断 UNKNOWN，原帽未提高。
- frozen REQUEST-INDEX SHA 0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2 未改；carry SHA aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f（55 rows/27 attempts）未改。6310/11/12/14 四请求 SHA 不变；唯一 6313 tracer body c87565616029c7816f83d1cc9a776d06953075ee21624c988438b0d9bb879e02 → fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10（20707B）。tx/N hash/timeout/顺序/次数/minProfit/caps/权限未变；新 SHA 未批、未执行。

## 回归 stdout/stderr/rc
命令 `python3 -m unittest -v test_remaining5`；离线，未调用真实 HTTPTransport。stdout /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/tmp/full.stdout SHA e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855（0B）；stderr /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/tmp/full.stderr SHA 8ae3aa5dd369e175c07ff976b5b65ee4acb4d47cf59c99fcdcf1a996400b3071；rc /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/tmp/full.rc SHA 9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa = 0，末尾 `Ran 27 tests ... OK`。测试名：
- TestActualLocalBoundary.test_T629_boundary_real_local_fs_proof_and_known_probe_validation
- TestActualLocalBoundary.test_formal_approval_source_symlink_and_wrong_path_reject
- TestFormalWiring.test_actual_authorization_validator_missing_wrong_file_SHA_and_unapproved_reject
- TestFormalWiring.test_fixed_T629_proof_and_T630_known_facts_no_global_writer_or_P4_probe
- TestFormalWiring.test_formal_bad_health_ID_header_and_role_stop_at_boundary
- TestFormalWiring.test_formal_fixed_entry_mock_authority_reaches_exact_five_under_same_flock
- TestFormalWiring.test_formal_partial_attempt_and_advanced_carry_never_retried
- TestReader.test_HTTP_status_failure_stop_and_five_rps_spacing
- TestReader.test_O_EXCL_hashchain_and_changed_diag_cannot_reset
- TestReader.test_attempt_failure_partial_retained_counted_and_not_retried
- TestReader.test_cumulative_cap_before_raw_write_no_cap_plus_one
- TestReader.test_default_preflight_and_formal_phase_gate_no_socket
- TestReader.test_fixed_five_requests_inner_tx_bytes_and_hash_state_anchor
- TestReader.test_formal_exception_report_preserves_attempt_unknown_and_carry
- TestReader.test_frozen27_plus5_32_then_plus1_refused_no_resume
- TestReader.test_health_ID_header_hash_RPC_error_stop_no_fallback
- TestReader.test_mechanical_baseline_reuse_and_read_loop_identity
- TestReader.test_new_approval_binding_source_request_fingerprints_and_formal_paths
- TestReader.test_role_order_ID_body_pins
- TestRealTree.test_real61_root_step_and60_nested_enter_exit_capacity
- TestRealTreePressure.test_real61_with_bounded_injected_storage_KECCAK_pressure
- TestTracer.test_actual_js_body_node_official_api_shim
- TestTransport.test_UTC_rollback_missing_mono_never_green
- TestTransport.test_connection_close_error_sampled_preserves_received_partial
- TestTransport.test_read_cap_no_plus_one_unknown_eof_and_exact_content_length
- TestTransport.test_real_HTTPResponse_62_declared_45_actual_EOF
- TestTransport.test_shared_transport_function_samples_call_boundaries_and_error

- JS API shim stdout/stderr/rc：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/tmp/t653-test-evidence/node-1792193822856064000-stdout.txt / -stderr.txt / -rc.txt，rc0，13 checks。
- 61帧容量 stdout/stderr/rc：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/tmp/t653-test-evidence/real61-1792193822664488000-stdout.txt / -stderr.txt / -rc.txt，rc0。

## 待审
- 0 RPC/SSH/生产写；未生成批准 true、未 stage/commit。slotMeaning/qualification/税务资格 UNKNOWN；无生产 ACCEPT。
- 根级 gpt-6.1-sol 独立逐 SHA 审核待做；余5次支出未获批。6313 SHA 变化需 T1 新批复。
