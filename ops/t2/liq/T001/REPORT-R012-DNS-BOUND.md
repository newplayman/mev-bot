[DONE] R012 DNS资源有界缺口离线修复，分支 liq/r012-dns-bound；基于 c990ce161af7351cd4d81d58723f6e33ff0d7877。
实现：进程级2个resolver slot，跨域名与transport共享；slot只在底层resolver结束后释放，容量等待受deadline限制且无resolver排队线程。
超时返回后resolver迟到结果仅留在本次局部状态，不会继续connect或复用；容量耗尽时现有调用路径fail closed并停止该轮。
底层系统DNS不可移植取消；若resolver永久挂起，占用slot直到进程退出，后续请求在deadline内取slot失败。
新增 tests/test_r012_dns_bounded.py：8个fake域名、多个transport、并发及重复超时、slot释放、迟到结果无connect。
保留既有prewarm/warm persistent reuse与reconnect实现及断言，未修改相应生产代码。
限定6模块命令：python3 -m pytest -q -p no:cacheprovider --basetemp=/Volumes/My\ Passport/Local-Migrations/codex-t2/tmp/pytest-r012-dns-bound tests/test_r011_send_prepare.py tests/test_r011_send_hardening.py tests/test_r011_send_independent_review.py tests/test_r012_recovery_invariants.py tests/test_r012_bm_requirements.py tests/test_r012_dns_bounded.py
结果：61 passed；stdout=/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-dns-bound-suite-stdout.txt；SHA256=48842a1ea44c0c8edafe4713092ed6f33ab4132cc793607c7ede45da13311391。
runner SHA256=242c7106eea38d8c57d83be9a6f76a4ebdfea2613b307ee6df2f3dc7402db0fa。
未访问网络/RPC/feed/WSS/SSH、真实key、钱包、节点、live或生产；未删除文件；不代表live READY。
待全新独立复审；本分支不合入、不生成用户live/preflight命令。
