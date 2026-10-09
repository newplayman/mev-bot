[DONE] R012 B2/M1离线修复已交付，分支 liq/r012-b2m1-fix；未合入。
基线：3745763aa55b6d54928b53108c7fed0d2f181522；runner SHA256 d87407a41ea29b2cf635ddc6f2afeafb7d3a8df976de4efd1bc47460994259e2。
规格：T001/R012-B2M1-FIX-SPEC.md SHA256 90e7a9488a69dd3c95c5aadcb00c2f80b649a596656a078273d47d6de9af9763。
测试改动 SHA256：test_r011_send_hardening.py 714950d45db803956ac72e8155137499c4a02c59e46a4d6b1a0dae44d100754d。
测试改动 SHA256：test_r012_recovery_invariants.py e41ddbe3dad383d3774416fc0927a797a5493416b9878cdff5bf0b59954018ac。
测试改动 SHA256：test_r012_bm_requirements.py 9486fcf8f22c09ec2c553de191215d892f3c17ac7c07b2872f746405431e1b5d。
B2：非白名单错误查已签两hash canonical receipt/nonce；无法确认则UNKNOWN保留reservation，无重发；确认结算后停场。
M1：deadline覆盖rate wait/DNS/connect/read/429 backoff；保留连接warm/reconnect及线程元数据检查。
新增3个反例：歧义发送reservation、slow limiter、fake slow DNS+clock+connection；原56测试均保留并适配新B2预期。
命令：pytest -q tests/test_r011_send_prepare.py tests/test_r011_send_hardening.py tests/test_r011_send_independent_review.py tests/test_r012_recovery_invariants.py tests/test_r012_bm_requirements.py
结果：59 passed in 2.58s；stdout原件 /Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-b2m1-focused-stdout-final.txt SHA256 987df3a906f9906cc7648a532b4d98c0990a6fc976e0d6007e45f7557ba209c4。
限制：全程fake离线；无真实网络、RPC、feed、key、wallet、节点、真钱或生产操作；此交付不构成READY。
DNS resolver worker超时后为daemon，调用线程按deadline失败关闭；底层系统解析可能在后台结束，但不会因此继续建立连接。
需由新的独立执行器审查；本执行器不自审PASS。未生成live/preflight命令。
