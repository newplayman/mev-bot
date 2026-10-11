# REPORT-C003-FEEDGUARD-DEPLOY（c2-liq，新机 18.188.1.151，2026-10-11T18:12Z）

结论：**[DONE] 只部署、未连 feed**（审查 §4 第 1–3 条）。FEED_FROZEN.json 未动；首连与解冻留给一级。
- 测试（§4.1）：新机 python3.14.4 venv，6ea9f29a 源码子集，`env -u FEED_CONN_LEDGER` 跑 test_feed_conn_guard / r028_funds_path / r028_trigger_runner / r040_sidecar_provider / r046_recorder / feed_recorder / seq_feed / seq_feed_offset → **181 passed, 2 skipped, 0 failed**（6.0 s）。`test_r028_phase2.py` 未跑：其依赖 `tools/onchain_research/r028_rpc_capture.py`→`r010_rpc_compare` 不在 6ea9f29a 树内（Mac 上能跑应是工作区未跟踪文件）。测试补装 eth-account / eth-utils / pycryptodome（仅 venv314）。
- 重建（§4.1，新目录，旧 pack 与证据未改）：`~/ohio_research/r046-feedguard-6ea9f29a-20261011T1900Z/`
  - 安全前提：被替换的 6 个文件在旧 pack 中的 SHA 与 6ea9f29a^ 完全一致 → 替换只引入闸门改动。
  - recorder-pack：r046_runtime ee2c31e2→d4699bf0、r046_recorder 962b798e→0bf21cb6，新增 feed_conn_guard 7d779531、feed_spill_queue 9c9c8de1；二进制 r040-rust-feed 不变（SHA 与 acceptance binary 钉一致，已断言）。
  - trigger-pack：同上 4 个 + r040_sidecar_provider bae9dbf2→f0f4cc44、r028_feed_provider 84dfdede→210568ef、r028_phase2 d61a6314→588bf544、tools/feed_recorder 38d55217→7778db5f。
  - SHA 钉：controller 仅改 RECORDER_PACK / RECORDER_RUN 指向新目录（1e962b62→4f5451ac）；recording-acceptance runtime_sha256 → d4699bf0（原件 .orig 保留，附注"须在一级首连时重新验收"）；deployment-manifest 10 项重算并加 feed_guard_commit（5c5e40d3）。controller 自带 `verify_manifest` 6 项全 true、failures=[]。
  - recorder-run 目录未创建（留给一级首连）。
- guard status（§4.2）：用户 ubuntu、FEED_CONN_LEDGER 未设 → `{"banned": null, "endpoints": {}, "ledger": "/home/ubuntu/.feed_conn_ledger.json"}`（ledger 文件尚不存在）。
- 最坏连接数（§4.3）：每小时 ≤6 次尝试、同时 ≤1 个连接、出现 4xx 后 0 次（闸门规格，未实测连接）。
- 18:50Z 补充 (1)：`r046-r041-emergency-20261011T1640Z/r028-live-config.json` 对调已核实（eira_az3→rpc.mainnet.chain.robinhood.com，rh_official→send-use2-az3.eiranodes.dev），已放 `DO_NOT_REUSE.json` 标记，原文件未改。**配置生成的路由↔主机断言 + 测试**属发送配置代码，按协议应交 codex luna；本次身份核验脚本已内置同一断言（route_identity.py）。
- 18:50Z 补充 (2) 路由身份核验（每路由 1 次 eth_chainId，模板映射，未开钱包密钥，不重试）：
  - eira_az3（send-use2-az3.eiranodes.dev）：HTTP 200，0x1237（4663）→ **PASS，未绑旧 IP**。
  - blockrazor_us（robinhood.blockrazor.io）：HTTP 400 "Invalid JSON request method"（send-only 预期）→ 认证被接受；发送可用性 UNKNOWN。
  - rh_official（rpc.mainnet.chain.robinhood.com，无认证公共 RPC）：**HTTP 403，Cloudflare "error code: 1010"** → 已停止，未重试。1010 通常是按客户端特征（如 Python-urllib 默认 UA）拒绝，未必是 IP 封禁；需一级判断（生产 transport 是否设 UA / 该端点是否本就拒 urllib）。
- 证据：新机 BUILD-LOG.json(10e18d51) / route-identity.json(89b63c02) / guard-status.txt(fbaa208a) / pytest-py314.txt(744e43dc)；本地副本 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/feedguard-deploy/`；脚本 `ops/c2/liq/feedguard/`。
