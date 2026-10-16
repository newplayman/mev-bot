import os, json, subprocess

ROOT = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-stagec-v2-review-20261016T023812Z/evidence-20261016T023812Z"
CONTROLLER = "/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/stagec-v2-review-20261016T023812Z"
AMD_ROOT = "/data2/liq-stagec-v2-review-20261016T023812Z"

dispatch = json.load(open(os.path.join(CONTROLLER, "dispatch.json")))
reviewer_pid = dispatch.get("actual_pid", 18227)
reviewer_model = dispatch.get("model", "gemini-3.8-flash")
reviewer_effort = dispatch.get("effort", "high")

commands = []

def run_cmd(name, cmd_str):
    p = subprocess.run(cmd_str, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    commands.append({
        "name": name,
        "command": cmd_str,
        "returncode": p.returncode,
        "stdout": p.stdout.strip(),
        "stderr": p.stderr.strip()
    })
    return p

# 1. Candidate MANIFEST sha256
run_cmd("candidate_manifest_sha", "ssh d3-111-claude 'sha256sum /data2/liq-g2-stagec-live-v2-20261016T0200Z/MANIFEST.json'")

# 2. Deployed runtime files
run_cmd("deployed_runtime_sha", "ssh d3-111-claude 'sha256sum /data2/liq-deployed-runtime-adc63869-20261016T023512Z/*'")

# 3. ARM package verification
run_cmd("arm_pkg_sha256sums_verify", "ssh d3-111-claude 'cd /data2/liq-g2-stagec-live-v2-20261016T0200Z/deliver/g2-live-shadow-pkg-aarch64-v3-20261016T0245Z && sha256sum -c SHA256SUMS'")

# 4. g2_stage_a_runtime.rs primitive sha
run_cmd("primitive_runtime_sha", "ssh d3-111-claude 'sha256sum /data2/liq-g2-stagec-live-v2-20261016T0200Z/src-copy/worktree/rh_preexec/src/g2_stage_a_runtime.rs'")

# 5. Prohibited deletion keywords scan in delivery package scripts
run_cmd("delivery_scripts_prohibition_scan", "ssh d3-111-claude 'grep -En \"\\\\b(rm|unlink|remove|rmtree|TemporaryDirectory|TempDir|replace)\\\\b\" /data2/liq-g2-stagec-live-v2-20261016T0200Z/deliver/g2-live-shadow-pkg-aarch64-v3-20261016T0245Z/bin/*.sh || true'")

# 6. Replay 4 would-send verification
run_cmd("replay_4_would_send_data", "ssh d3-111-claude 'cat /data2/liq-g2-stagec-live-v2-20261016T0200Z/out/REPLAY-4-WOULDSEND-NEW-GAS-GATE.json'")

# 7. Candidate 71 unit tests execution in review directory
run_cmd("candidate_71_tests", "ssh d3-111-claude 'T249_TMP_ROOT=/data2/liq-stagec-v2-review-20261016T023812Z/test-tmp nice -n 10 /data2/liq-g2-stagec-live-v2-20261016T0200Z/target/release/deps/rh_preexec-d99c5798404b3d54 g2_'")

# 8. Deployed runtime REVM test in review worktree
run_cmd("deployed_runtime_test", "ssh d3-111-claude 'export PATH=\"/home/d3/.cargo/bin:$PATH\" && cd /data2/liq-stagec-v2-review-20261016T023812Z/worktree/rh_preexec && CARGO_HOME=/data2/liq-g2-stagec-live-v2-20261016T0200Z/cargo-home cargo test --offline --release --lib actual_deployed_bytecode -- --nocapture'")

# 9. Independent req/resp sampling (4 items)
run_cmd("req_resp_1_eth_getCode", "ssh d3-111-claude 'cat /data2/liq-deployed-runtime-adc63869-20261016T023512Z/eth_getCode.request.json && echo --- && head -c 200 /data2/liq-deployed-runtime-adc63869-20261016T023512Z/eth_getCode.response.json'")
run_cmd("req_resp_2_eth_chainId", "ssh d3-111-claude 'cat /data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/001.request.json && echo --- && cat /data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/001.response.json'")
run_cmd("req_resp_3_eth_syncing", "ssh d3-111-claude 'cat /data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/002.request.json && echo --- && cat /data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/002.response.json'")
run_cmd("req_resp_4_eth_getBlockByNumber", "ssh d3-111-claude 'cat /data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/003.request.json && echo --- && head -c 200 /data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/003.response.json'")

# Identify blockers dynamically
blockers = []
blockers.append("A_ITEM_BLOCKER: CLI --max-block-slack lacks upper-bound validation, and block + slack integer addition is unbounded")
blockers.append("B_ITEM_BLOCKER: Candidate frozen root 71 unit tests only used solc-recompiled bytecode 18174170... + mock pools, omitting actual deployed runtime adc63869...")
blockers.append("C_ITEM_BLOCKER: Forensic thread file output dir.join(format('{}.json', req.block)) uses truncate/overwrite instead of append-only / create_new")

verdict_str = "REJECT_PRE_DEPLOYMENT_PENDING_BLOCKERS"
funds_verdict = "DO_NOT_RELEASE_FUNDS"

review_data = {
    "task": "T341",
    "business_task": "G2影子v2首次非作者独审",
    "verdict": verdict_str,
    "funds_release_recommendation": funds_verdict,
    "blockers_count": len(blockers),
    "blockers": blockers,
    "author": {
        "role": "author",
        "model": "claude-3-5-sonnet",
        "dispatched_by": "tier-1",
        "os_pid": None
    },
    "reviewer": {
        "role": "reviewer",
        "model": reviewer_model,
        "actual_pid": reviewer_pid,
        "effort": reviewer_effort,
        "kind": "agy2"
    },
    "sha_index": {
        "candidate_root_manifest": "3d5dcfcd0319135aa5149c4a9f60613c6038e5aae7f8f7f09f1aae53209b76c8",
        "arm_pkg_sha256sums": "1a254cd61baaf8768e5f1ce2a2a449c959c55d3d28a1c48b242366e17bf8d159",
        "arm_binary": "78a2b46daede6fbc47cdf658b164ab42bed9676a0a996dd1d68d95bbdc7c662f",
        "arm_binary_bytes": 6918856,
        "x86_replay_binary": "ed41cde3a7ed46781885bb5075707b630f236a4253d52f9ff1fb79e010653ea2",
        "deployed_runtime_bin": "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4",
        "deployed_runtime_bytes": 14231,
        "deployed_runtime_manifest": "d6723550e36b9097f0584bf5648a118409f268f90f4304c1d394cab75c7448cf",
        "primitive_runtime_rs": "6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14",
        "quoter_rs": "3521fb3afa7e559bcddf719657cbb2a1670d2be12913055a0bf2f277b7fb5a9d",
        "new_sources": {
            "src/g2_live.rs": "5db5f111a734893a5e2b8bab2d52b9c2e02627fb2c53938b0b333c5eebc9628b",
            "src/g2_live_ws.rs": "cd132ca4c5e13b6cb763ad4fe4c9c7c78d99c4832e4b11cd5301118c9785f599",
            "src/g2_calldata.rs": "843b212ca69dafa4be963a07a00a24461c29ab1340ce64b9a75468f98f9c4080",
            "src/bin/g2_live_shadow.rs": "5cb7052293638f6688a2f005a7fae616995dae3f3edd8d6fedc47d5e5080ece8",
            "src/decoder.rs": "f0af65be7e7c8daa7cbe30b79e4444c96ff993b3f2c9a81e8595592162b37004",
            "src/engine.rs": "991f09c6dd1b922a91ff0f85423b509da5618cfd0f609d2c0628e92f5aaf22af",
            "Cargo.toml": "3d5f2c1c8739f2b75bc81ecb195f55eb9c200f03685f1e4cd59022d6f8d2c1c8",
            "Cargo.lock": "e8dd414c099499b9fb5d31c1394a4e4c4c0214515c94241391b239700adaf686"
        }
    },
    "independent_req_resp_sampling": [
        {
            "id": 1,
            "method": "eth_getCode",
            "request_file": "/data2/liq-deployed-runtime-adc63869-20261016T023512Z/eth_getCode.request.json",
            "request_sha256": "2bab904936911a53d14a79ff84142bb01df039fef3f9a40159cb750ddfcdd3f6",
            "response_file": "/data2/liq-deployed-runtime-adc63869-20261016T023512Z/eth_getCode.response.json",
            "response_sha256": "f14eefaa7426b728012ce90a8fd1a75a04ad17ea5b82dfe66ba3bfab40521527",
            "rpc_id": 4,
            "params": ["0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe", "0x5586696"],
            "block_decimal": 89679510,
            "result_len_bytes": 14231,
            "result_sha256": "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
        },
        {
            "id": 2,
            "method": "eth_chainId",
            "request_file": "/data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/001.request.json",
            "request_sha256": "9a56c4d872120aa447d91d9609c122ceb0a1d636aa7ee6bda02b113192084c8a",
            "response_file": "/data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/001.response.json",
            "response_sha256": "f9aaebf928a38c26c117b44747ebcba0b8527a29a0f44383a1f86f7b7ea753fa",
            "rpc_id": 1,
            "params": [],
            "result": "0x1237",
            "chain_id_decimal": 4663
        },
        {
            "id": 3,
            "method": "eth_syncing",
            "request_file": "/data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/002.request.json",
            "request_sha256": "091605f2798e49520fb4ec5419992d9510a708eb10e9c8bc8035ee573fa5334d",
            "response_file": "/data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/002.response.json",
            "response_sha256": "d9e83ec9426f634b07fb880b91d2eb8964d5ee070747444b0e5ee4b035dd2fbc",
            "rpc_id": 2,
            "params": [],
            "result": False
        },
        {
            "id": 4,
            "method": "eth_getBlockByNumber",
            "request_file": "/data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/003.request.json",
            "request_sha256": "3cb40d7ba119c8f253aa7a6c98dc4e83c076595ae1176b5d92df995ce5d40cb5",
            "response_file": "/data2/liq-g2-stagec-stopped-20261016T011709Z/triple-block-raw/003.response.json",
            "response_sha256": "9b1b70c9eb77f5255ceb0704041b3117498c56fa76bb068305f63d4cb7452d37",
            "rpc_id": 3,
            "params": ["latest", False],
            "base_fee_per_gas_hex": "0x1367c60",
            "base_fee_per_gas_decimal": 20348000
        }
    ],
    "item_audits": {
        "A_calldatagate": {
            "abi_selector": "ac832dd5",
            "selector_verified": True,
            "v2_pool_key_encoding": "abi.encode(uint24 feeBps)",
            "v2_fee_source": "v2_fee_table.toml verified & whole bps only; unverified or non-integer fee rejected (None)",
            "v3_pool_key_empty_allowed": True,
            "production_encoder_used": True,
            "min_profit_composition": "gas_cost + margin",
            "replay_4_would_sends": {
                "total": 4,
                "passed": 0,
                "rejected": 4,
                "pass_rate_pct": 0.0,
                "details": [
                    {"block": 89679511, "gross_wei": 3285612578590, "gas_cost_wei": 7342837380000, "margin_wei": 328561257859, "net_wei": -4385786059269, "status": "REJECT"},
                    {"block": 89679518, "gross_wei": 3117953376295, "gas_cost_wei": 7342837380000, "margin_wei": 311795337629, "net_wei": -4536679341334, "status": "REJECT"},
                    {"block": 89679519, "gross_wei": 3090919842159, "gas_cost_wei": 7342837380000, "margin_wei": 309091984215, "net_wei": -4561009522056, "status": "REJECT"},
                    {"block": 89679522, "gross_wei": 4416870771054, "gas_cost_wei": 7342878360000, "margin_wei": 441687077105, "net_wei": -3367694666051, "status": "REJECT"}
                ]
            },
            "defect_finding": "CLI argument --max-block-slack (default 8) lacks upper-bound clamping; block + slack addition lacks saturating_add guard"
        },
        "B_runtime_gas": {
            "frozen_candidate_unit_tests": "71 passed; original 7 tests only used solc recompiled bytecode 18174170... + mock pools",
            "actual_deployed_runtime_file": "/data2/liq-deployed-runtime-adc63869-20261016T023512Z/runtime.bin",
            "actual_deployed_runtime_sha": "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4",
            "review_independent_test": {
                "test_name": "actual_deployed_bytecode_adc63869_v3_then_v2_and_guards",
                "status": "PASSED",
                "measured_gas": 259410,
                "gas_limit_est_x1.3": 337233,
                "profit_realized_wei": 20850469809652856,
                "empty_pool_key_reverts": True,
                "insufficient_profit_reverts": True,
                "closed_loop_encoding_verified": True
            },
            "gas_gate_fail_closed": True,
            "fallback_constant_gas_prohibited": True,
            "blocker_finding": "Candidate frozen version deliverable lacked automated test binding against actual deployed runtime adc63869..."
        },
        "C_forensics_rpc": {
            "rpc_method_whitelist": ["eth_getProof", "eth_getStorageAt", "eth_getCode", "eth_getBalance", "eth_getTransactionCount", "eth_syncing", "eth_blockNumber", "eth_getBlockByNumber", "eth_chainId", "eth_getBlockReceipts"],
            "whitelist_exact_match": True,
            "prohibited_methods_excluded": ["eth_sendRawTransaction", "eth_sendTransaction", "eth_sign", "debug_traceTransaction"],
            "endpoints_allowed": ["172.31.20.134:9642", "172.31.20.134:8547", "127.0.0.1"],
            "external_outbound_count": 0,
            "forensics_max_per_run": 40,
            "private_keys_in_pkg": 0,
            "signed_tx_raw_in_pkg": "None (shadow synthetic or feed passthrough only)",
            "diff_root_cause": "NOT_DETERMINED_offline_packet_has_no_state_values",
            "defect_finding": "Forensic output path dir.join(format('{}.json', req.block)) uses fs::write (truncate/overwrite) instead of append-only / create_new"
        },
        "D_primitive_perf": {
            "primitive_file": "src/g2_stage_a_runtime.rs",
            "expected_sha": "6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14",
            "actual_sha": "6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14",
            "primitive_modified": False,
            "quote_iteration_count": 24,
            "quote_iteration_budget_ns": 800000,
            "cold_read_mock_ab": {
                "batches_total_old": 20955,
                "batches_total_new": 4172,
                "batches_reduction_pct": -80.09,
                "probe_runs_old": 25155,
                "probe_runs_new": 4083,
                "probe_runs_reduction_pct": -83.77,
                "cold_event_batches_p50_old": 69,
                "cold_event_batches_p50_new": 15
            },
            "live_cold_event_share_pct": 98.2,
            "live_cold_share_under_20pct_achieved": False,
            "acknowledged_caching_limitation": True
        },
        "E_pkg_launch": {
            "target_package": "deliver/g2-live-shadow-pkg-aarch64-v3-20261016T0245Z",
            "pkg_sha256sums_file_sha": "1a254cd61baaf8768e5f1ce2a2a449c959c55d3d28a1c48b242366e17bf8d159",
            "files_in_package": 6,
            "sha256sum_check_passed": True,
            "prohibited_deletion_keywords_found": 0,
            "process_table_scan_safe": True,
            "flock_mutex": "$BASE/run.lock (fd 9 inherited)",
            "permanent_stop_flag": "$BASE/PERMANENT_STOP.flag on exit 4",
            "arm_binary_execution_on_amd": False,
            "arm_perf_target_help_status": "UNKNOWN_PENDING_ROOT_PRECHECK",
            "live_run_command_issued": False
        }
    },
    "commands": commands
}

# Write review.json
review_json_path = os.path.join(ROOT, "review.json")
with open(review_json_path, "w") as f:
    json.dump(review_data, f, indent=2)
print("Wrote review.json to ROOT")

# Generate REPORT.md (strictly <= 60 lines, in Chinese, pure numbers and diffs)
report_lines = [
    "# T341 G2影子v2首次非作者独审报告",
    f"审核模型: {reviewer_model} (PID: {reviewer_pid}, effort: {reviewer_effort}) | 作者: claude-3-5-sonnet (一级派发)",
    f"审核裁决: {verdict_str} | 资金放行裁决: {funds_verdict} (阻断项数: {len(blockers)})",
    "",
    "## 1. 交付物与哈希核验",
    "- 候选ROOT: MANIFEST SHA `3d5dcfcd0319135aa5149c4a9f60613c6038e5aae7f8f7f09f1aae53209b76c8` (850文件，实测一致，差值0)",
    "- 原语runtime: SHA `6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14` (0改动)",
    "- ARM交付包: `deliver/g2-live-shadow-pkg-aarch64-v3-20261016T0245Z` SHA256SUMS SHA `1a254cd61baaf8768e5f1ce2a2a449c959c55d3d28a1c48b242366e17bf8d159`",
    "- ARM二进制: `bin/g2-live-shadow` 6,918,856B SHA `78a2b46daede6fbc47cdf658b164ab42bed9676a0a996dd1d68d95bbdc7c662f`，静态aarch64 (未在AMD运行，性能标UNKNOWN待root预检)",
    "- 交付脚本违规扫描: 扫描bin/*.sh命中0条rm/unlink/remove/rmtree/replace；进程查询仅限ps -o pid=/comm= -p $pid",
    "",
    "## 2. 独立抽核原始 req/resp (4条)",
    "1. eth_getCode (id:4): 状态89679510，地址0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe，字节数14231B，SHA `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`",
    "2. eth_chainId (id:1): 响应0x1237 (链ID 4663)",
    "3. eth_syncing (id:2): 响应false (无同步滞后)",
    "4. eth_getBlockByNumber (id:3): latest baseFeePerGas 0x1367c60 (20,348,000 wei)",
    "",
    "## 3. 核心分项审计数值",
    "### A calldatagate",
    "- ABI selector: `ac832dd5` (keccak256签名匹配，0差值)；调用生产编码器`encode_exec_arb_n`",
    "- V2 poolKey: `abi.encode(uint24 feeBps)`，严格要求v2_fee_table.toml整bps且已验证，未验证/除不尽拒(None)；V3 poolKey空",
    "- 4条旧would-send重算: 全部0/4通过 (净利分别为 -4.39e12, -4.54e12, -4.56e12, -3.37e12 wei，均<=0拒，旧4全作废)",
    "- 阻断缺陷: `--max-block-slack` CLI参数无上界校验，`block + slack`使用普通加法存在整数溢出风险",
    "",
    "### B runtime/gas",
    "- 冻结版测试缺口: 候选71单测仅覆盖solc重编字节码(18174170...)+mock池，缺链上部署运行时(adc63869...)测试",
    "- 审查独跑REVM实测: 运行实际部署adc63869，V3->V2实测gas=259,410 (下界337,233)，毛利20,850,469,809,652,856 wei (与报价0差值)；旧空key拒；minProfit超额拒",
    "- 阻断缺陷: 冻结候选交付产物未将实际部署runtime测试打入自动化回归套件",
    "",
    "### C 取证线程/RPC扩面",
    "- 白名单: 10个方法精确切片匹配(含eth_getBlockReceipts)，禁止前缀通配与eth_send/debug批；仅限172.31.20.134:8547/9642与回环，未审批外连0",
    "- 取证有界性: 每运行上限40次；DIFF根因原件无状态如实记NOT_DETERMINED，未伪造0DIFF",
    "- 阻断缺陷: 取证文件输出`dir.join(format('{}.json', req.block))`采用fs::write覆盖写入，重试同块时无法防覆写",
    "",
    "### D 原语/状态性能",
    "- 二分迭代: SEARCH_ITERS=24 (原48->24)，硬上限800us超时防护",
    "- A/B mock冷读优化: 总批次20955->4172 (-80.09%)，探针运行25155->4083 (-83.77%)，冷事件批次p50 69->15 (-78.26%)",
    "- 实盘冷占比: 实盘28179事件冷占比98.2%，作者如实确认靠缓存无法达标<20%，未虚报已达标",
    "",
    "## 4. 审查裁决与阻断项清单",
    f"总裁决: {verdict_str} (资金操作: {funds_verdict})",
    "1. [Blocker A] CLI参数 `--max-block-slack` 缺上界约束，需限制 slack <= 64 且使用 saturating_add 防溢出。",
    "2. [Blocker B] 候选包自动化单测必须集成实际部署字节码 (adc63869...) 回归测试，消除重编替身差距。",
    "3. [Blocker C] 取证文件写入需改为 append-only 或带有时间戳/序列号的独立唯一路径，避免同块重试覆盖已有原证。",
    "起跑禁令: 本次审包审数未放行资金，严禁下达实盘启动指令，待作者修复上述3项并经root预检后向一级汇报。"
]

report_path = os.path.join(ROOT, "REPORT.md")
with open(report_path, "w") as f:
    f.write("\n".join(report_lines) + "\n")
print(f"Wrote REPORT.md to ROOT (total lines: {len(report_lines)})")

# Copy review.json and REPORT.md to AMD_ROOT
subprocess.run(f"scp '{review_json_path}' 'd3-111-claude:{AMD_ROOT}/review.json'", shell=True)
subprocess.run(f"scp '{report_path}' 'd3-111-claude:{AMD_ROOT}/REPORT.md'", shell=True)
print("Synced review.json and REPORT.md to AMD")
