[REPORT_META] Task=R-G06 Model=gemini-3.8-flash-medium Branch=gen/rg06-endpoints CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-rg06
[AUTH_SCOPE] TargetEndpoints=https://rpc.nodeflare.app/robinhood/public,https://lb.routeme.sh/rpc/evm/4663 ExpectedChainId=0x1237(4663) FrozenWindow=78181879..84107863
[PACING_POLICY] Pacer=EndpointPacer SharedDB=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db HardCap=5.0rps RateLimit=2.0rps Timeout=10.0s Retries=0
[ANTI_FRAUD_RULE] 1.无预设写死结论句(变量拼装可翻转); 2.无主观形容词(紧跟实测差值); 3.退化样本(n=0)显式标DEGENERATE排除出总判
[TIME_START_UTC] 2026-10-09T14:21:16.107862Z
[TIME_END_UTC] 2026-10-09T14:21:34.425816Z
[DATA_TABLE_HEADER] | alias | chain | head | call | archive | log | span | rtt | rawSHA | 状态/失败原因 |
[DATA_TABLE_ROW_1] | rh_nodeflare | 失败(None) | 未测 | 未测 | 未测 | 未测 | 0 | 无法折算(超时) | 93260ba2c96869d99ffd1305a691960a61d9440137eacda9628c747b91087777 | REJECTED: URLError (SSL handshake timed out 15292ms) |
[DATA_TABLE_ROW_2] | rh_routeme | 失败(None) | 未测 | 未测 | 未测 | 未测 | 0 | 3021ms | f5d8b1084c5531833672a397b604f01d67cd443ef25b42aa4cf2ea655e1e9933 | REJECTED: HTTP 429 (-32029 public rate limit exceeded sign-up required) |
[DEGENERATE_AUDIT] nodeflare_head_archive_log=DEGENERATE(n=0,chain_failed); routeme_head_archive_log=DEGENERATE(n=0,chain_failed); 均排除出总判
[POOL_PATCH_ACTION] 更新 tools/onchain_research/rh_rpc_pool.json: 拒绝候选追加上述2端点; 现有Tier0(5端点)/Tier2(Alchemy)配置与cap/rps完全未变
[TEST_SUITE_1] tests/test_gen_rg06_probe.py (4 passed): test_chain_id_mismatch_halts_immediately, test_zero_hex_and_empty_not_assigned_archive_or_logs, test_pool_json_patching_preserves_existing_endpoints, test_anti_fraud_rules_and_reversibility
[TEST_SUITE_2] tests/test_gen_rh_rpc_pool.py (28 passed): Regression verified, 0 broken
[RAW_PATHS] Summary=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rg06/rg06_probe_summary.json (SHA256: 0b95816d0642f9cae1091490393d88d44095ae28bc79a67ef02830a433dc0719)
[RAW_PATHS] Nodeflare=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rg06/probe_raw_rh_nodeflare.json
[RAW_PATHS] Routeme=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rg06/probe_raw_rh_routeme.json
[SAFE_AUDIT] 无删改非许可文件目录, 无交易/私钥/资金, 未读取Alchemy凭据, 未启停G001/G002b进程
[GIT_STATUS] Clean working tree upon commit, no uncommitted files
[COMMIT_SHA] PENDING_COMMIT
