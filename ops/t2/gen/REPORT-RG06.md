[DONE] R-G06 候选端点离线校对审计完成；修正拒绝原因与延迟对账，不改既有池配置
- 任务范围与授权：CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-rg06，分支 gen/rg06-endpoints；无新增RPC，保留原raw不改。
- 代码提交SHA：d7c96123fa3f5218571901a39543e951f0588571 (已固化提交，不填将来commitSHA)。
- 真实请求核对：nodeflare与routeme各自仅发1次eth_chainId(共2次)，无后续head/call/logs请求外溢；其余cap全为UNKNOWN/未测(n=0退化)。
- 可用性与拒绝原因判定：本次实测没有合格端点，但因限流与握手超时不可永久证伪可用性；未观察到chainId严禁标CHAIN_ID_MISMATCH。
- 拒绝原因修正：nodeflare修正为"Query failed: timeout (SSL handshake timed out)"；routeme修正为"HTTP 429 Too Many Requests (public rate limit exceeded)"。
- 延迟与响应体校对：routeme真实telemetry延迟为488ms(纠正原3021ms笔误)，响应体198B；nodeflare延迟10020ms(握手超时，0B无响应体)。
- SHA对象严格区分：
  * 原文件完整bytes SHA256: probe_raw_rh_nodeflare.json=93260ba2c96869d99ffd1305a691960a61d9440137eacda9628c747b91087777; probe_raw_rh_routeme.json=f5d8b1084c5531833672a397b604f01d67cd443ef25b42aa4cf2ea655e1e9933; rg06_probe_summary.json=0b95816d0642f9cae1091490393d88d44095ae28bc79a67ef02830a433dc0719
  * HTTP响应体bytes SHA256: nodeflare=无(None); routeme=9926889e7012d39c9313b7f767f6d45deb0bb1f4e8728b90a7b0d050b03b4c15
  * raw自引用内嵌哈希: 仅为序列化中间字段(c96211f2...与6a33fb2a...)，非文件完整bytes SHA
- 既有池保护：tools/onchain_research/rh_rpc_pool.json 中 Tier 0 五端点与 Tier 2 Alchemy 的 priority/cap/rps 完全零改动。
- 离线测试验证：pytest tests/test_gen_rg06_probe.py tests/test_gen_rh_rpc_pool.py (34 passed in 19s)，涵盖原始telemetry对账与无误标mismatch验证。
- 审计合规：未启停G001/G002b，无交易/私钥/签名/资金，无外网额外探测，工作树状态干净。
