[DONE] C024b 离线修复与验证（不部署、未开批）
- Commit: `de4b4879` — liq: C024b import out of try + parse-failure-rate gate
- Runtime SHA256: `95d2f868205e7107531f1ce0161aef9fcff415c5680e7fb7b8c1a3c22380838c`
- Controller SHA256: `6c0621dc64974fb6f1fde331104aecdd98ac9213bcfb3e37352ba2a22f59ebb4`
- C020 runtime/controller 合计 6 insertions / 2 deletions（8 行变更；低于 20 行）；资金/延迟/批次/预算/闸门参数未改。
- `pytest -q ops/c2/liq/tests/test_c020_controller.py ops/c2/liq/tests/test_c024b_import_failrate.py` → **25 passed in 29.33s**。
- 新测试覆盖 import 注入失败 → UNKNOWN、golden sidecar 事件注入解析错误率超过 5% 且事件数达到 50 → UNKNOWN、原始回放 827 触发。
- 离线原回放：fixture SHA `5d5a8b6a5b8a96a864617c05965bd4455b9022b58a23766410fa802c35d581aa`；8,395 rows / 7,221 events / 11 parse failures / **827 triggers**；831 selector hits，4 笔 trailing RLP；`network_used=false`，无 sidecar。
- `c020-stage-manifest.json` 已登记 controller/runtime/新测试 SHA 与 C024b 验证结果。
- commit 仅含 stage manifest、runtime、controller、新测试四个 allowlist 文件。
