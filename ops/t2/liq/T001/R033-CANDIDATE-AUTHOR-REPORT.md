[DONE] R033
1. Commit `b854a1b8da43ecdbea36a2fc2e37b72c022d5e76`（含实现提交），分支 `liq/r033-presign`；`git cat-file -e` 通过，提交后工作树干净。
2. 预签发生在等帧前：estimateGas+margin/hardcap、baseFee+tip/cap、warm route、sign/cache(raw/hash/nonce/gas/time)；收帧后至SEND_START无辅助RPC/keyload/sign/warmStatus。
3. 缓存60秒刷新、run deadline≤900秒；过期/超时旧未发hash记NOT_SENT_DISCARDED，同nonce重签；超cap/近阈值fail closed；socket.timeout仅返回无事件，不重连。
4. timing记录recv→match、match→SEND_START、各route SEND_START→ACK及独立presign耗时；无效单调时间标局部UNKNOWN。
5. fake main帧→cached send→canonical receipt SETTLED；顺序断言及同nonce不同hash刷新见测试/stdout。
6. `pytest -q tests/test_r028*.py`：45 passed，stdout `ops/t2/liq/T001/R033-PYTEST-STDOUT.txt`（SHA256 `8f5e74ee2bc9a663e3f55d6b5702a31bf48310b3223daf377333a701519c641c`）。
7. 全仓 `pytest -q`：2026 passed、3 failed（`test_liq_wsnet_timer.py`、`tools/test_check_no_synthetic.py`、`tools/test_cu_ledger_backfill.py`）；均未改相关文件，未在基线复跑，故不宣称基线失败。
8. 完整实现增量diff（相对729a764f，报告自身不含入patch）：`/Volumes/My Passport/Local-Migrations/codex-t2/r033-artifacts/R033-full.diff`，SHA256 `bcefe85e453adb987e90ecc42e3af85e71ef10250421d00017665ff07d94e59c`。
9. runner SHA `203eda90f20c9b8cd7bafe303e1c1175c112887490938fe442ff789b6db77247`；provider SHA `a4bb84a559a708a72a856b7190b425c9ab0a834632feb839d66e658c9d83ccfc`。
10. config SHA `eda3d3e2eb3738f6628838aac84df4ce889b0a441c63341d566ff2b8b674426d`；测试SHA `59fe94a6d3056a8d0dc6ee31f5d526885f83f912538672b2f3ee1b725f18e9b4`。
11. 全过程仅fake；未连接真实feed/HTTP/RPC/SSH，未读真key、真钱签名或广播；未合根、未跑真实预飞/冒烟。交一级复审。
