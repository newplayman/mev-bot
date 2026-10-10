[DONE] R033 B4返修
1. 修复提交 `ba38ecdc21616464e7316d16e895afe8f3a1b54d`，branch `liq/r033-presign`；本次测试后工作树干净。
2. B4未来match时间戳不再写nonce `UNKNOWN`；仅以 `NOT_SENT_DISCARDED` 记录缓存hash、触发hash及 `timing_status=UNKNOWN`，立即停且不广播。
3. `presign_cache_seconds` 强制 0<TTL≤60；无效值在预签前fail closed。
4. fee near-cap在等trigger前记录数值维护行、SIGNED后NOT_SENT_DISCARDED，再重估/签名/复核；默认最多2次维护尝试，持续near-cap安全停止；超cap写数值证据后停，不抬fee cap。
5. fake反例覆盖未来match、TTL非法、near-cap刷新至正常、持续near-cap有界停、超cap停；`pytest -q tests/test_r028*.py`：52 passed，stdout SHA `04a076116f0cb7334b07f62db7776343a5282c7446ad97ea6e8a9bbb76427793`。
6. 前轮全仓结果为2026 passed/3 failed；未重跑全仓。具体 nodeid/断言摘录归档于 `/Volumes/My Passport/Local-Migrations/codex-t2/r033-artifacts/R033-FULL-SUITE-FAILURES.txt`，SHA `eb0d05d75c272f309c6a8633389b050770c55d6bf53a30355fcca8ae1301c08a`；原完整stdout未持久化，报告只引用已捕获摘录，不称基线失败。
7. 相对729a764f完整代码diff：`/Volumes/My Passport/Local-Migrations/codex-t2/r033-artifacts/R033-full.diff`，SHA `db92eb52f50e4f1d69e62eae719a47c5c27d54824fed8cb327a6ebbb049d464d`。
8. SHA：runner `170a7d554c4efd4eccc8a6185ef2b7a8aedabe79d6f071119bc98a94609955c7`；provider `a4bb84a559a708a72a856b7190b425c9ab0a834632feb839d66e658c9d83ccfc`。
9. SHA：config `330db638f61b1fd7feed0c268df39a37a0f959e0bd7b4f04b500a77200f9e0af`；tests `0813a0fec7ddb9247a255de3218c059514d64f0adaf4e59eb6b95bdbb27f0362`。
10. 全部验证仅fake；未跑真实预飞/冒烟、未合根。交一级复审。
