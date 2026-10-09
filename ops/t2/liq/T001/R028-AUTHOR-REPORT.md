[DONE] R028 阶段2/3原型交付，阶段2现场采集待依赖闸门
候选提交：`9b9204c93062202fc7c4bf23aa853973898a8958` + 闸门修订 `90d6ce5c07512e2901120232648cd7194eda2393`；分支 `liq/r028-e2e-prototype`，提交后工作树 clean。
完整代码差异：`git diff 9b9204c^..90d6ce5`；池证据：`ops/t2/liq/T001/R028-POOL-SELECTION.md`。
作者测试：`python3 -m pytest -q tests/test_r028_funds_path.py tests/test_r028_phase2.py tests/test_r011_send_prepare.py tests/test_r011_send_hardening.py tests/test_r011_send_independent_review.py` → `69 passed in 2.55s`。
原 stdout：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r028-e2e-prototype/author-tests.stdout.txt`；SHA256 `8ffe8d25c623c3a498c34b2d2fc4ad8dde43b4ca0822ab894af4072d26f7483d`。
池候选 `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`：历史真实日志 100162 笔；对照池 8766 笔，差 91396 笔；独立历史段 Swap topic 样本为 71 对 7。
阶段2未启动：未核实阶段1验收与 R018 10min PASS、新代码 SHA/测试 stdout、零 feed 进程/连接；无 feed socket 已创建。
启动入口需复制到 Ohio 并提供两份验收 manifest：`python3 scripts/liq_wsnet/r028_phase2.py --phase1-manifest <phase1.json> --r018-manifest <r018-10m-pass.json> --run-id <UTC-ID> --out-dir /home/ubuntu/ohio_research/liq-r028-e2e/run-<UTC-ID> --start-capture`。
阶段2闸门核对 R018 源/测试 stdout SHA、10min PASS、零连接、共享锁；每源≤1.5 rps，4xx停采并通知，断线至少60s、最多3次重连，原始输出≤450MiB停采/总上限500MiB。
`r028_funds_path.py` 仅提供离线状态/journal 原型；warm 检查、BR 6秒节流、预算与 UNKNOWN 停止、区块位置/seq/竞争者 proxy 和纳秒拆分均可 fake 验证。
未读取 `probe_key`、未签名、未广播；阶段3完整diff交一级审，新 SHA 未获接受前不进入真实预飞或发送。
`R028-POOL-SELECTION.md` SHA256 `4920069382e316b524bdd045732b56ab4a1af9aabbacb425f260a0ffb4388c35`。
`scripts/liq_wsnet/r028_funds_path.py` SHA256 `3821dda3d3152b75e02210b939239be5dc893d18d1f3d3d677da22e9ab76c8f7`。
`scripts/liq_wsnet/r028_phase2.py` SHA256 `0ae9bf1b59908bda7f41a5facfde3cd244be328552b7c0f01ddc8cca5ce3dafd`。
`tests/test_r028_funds_path.py` SHA256 `a86d466f919412e562b79994f1744933482abd96ca2ddaee6daba351d8671cb5`；`tests/test_r028_phase2.py` SHA256 `d6ee16250f4045a34c4fffce66623d58e3b160614a14ec4b42f2070d808c3e7e`。
`tools/onchain_research/r028_rpc_capture.py` SHA256 `0803298f578b52789b676dded5f2874706f2fb53283c400fadd149f574d3cc76`。
`tools/r028_align_feed_rpc.py` SHA256 `a1b71511403933adde899069edb05c5970156b2ee6d46e2720abeff2b50b38af`；`tools/r028_feed_capture.py` SHA256 `44996c7f2033205c9d72f8e56a4254845447a88b7c3b2668e0472a14bb32e711`。
