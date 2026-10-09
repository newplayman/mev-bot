[DONE] R-022 BlockRazor send-only 修复已冻结，等待根与一级审查。
分支：`liq/r022-send-only`；实现提交：`78f8985e0a4973420eca3868fe37568640c200b7`（基于 `25e8cc8f6e1683b141a55a37781c2653dc7d90fb`）。
仅在 `read_methods:false`、eth_chainId、HTTP 400、指定错误消息、持久 socket 条件全部满足时接受 warm；403、其他400、关闭连接及默认路由照旧失败/验身份。
M1 warm/reuse ≥1s 与异常重连 INVALID 逻辑保留；canonical 身份校验不豁免；send_support 保持 UNKNOWN。
生产 runner 差异：34 insertions / 1 deletion（35 行）；完整零上下文 diff：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r022-production-diff.patch`，50 行，SHA256 `07b99daf59d7acee643907e5e7f8fdb02695c6ae4c1f17c07c3d4f4f79ed5096`。
runner SHA256 `ea6adb1fa40e2aa29f2862d33dbf306fc4b2d58175c7c81dc55a59cee5b18e99`；配置 SHA256 `da499e3c41ded95cb7c626f82c366680b70b945a2eab3782a3ca087fb8f40a4f`。
验证命令：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider --basetemp='/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r022-final2-pytest' tests/test_r011_send_prepare.py tests/test_r011_send_hardening.py tests/test_r011_send_independent_review.py tests/test_r012_recovery_invariants.py tests/test_r012_bm_requirements.py tests/test_r012_dns_bounded.py tests/test_r022_send_only.py`。
原 stdout：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r022-send-only-suite-stdout.txt`；`67 passed in 3.31s`；SHA256 `3d66e2deebc53daf678b44c384777393d73c5a58b70b956f8458e57fc62a3c87`。
离线 fake 覆盖 HTTP400 warm/reuse、stub send、preflight 输出、默认 route 身份检查与 403/非预期400/连接关闭拒绝；未访问 Ohio、真实 HTTP/RPC、密钥或钱包。
风险/未现场：实际 BlockRazor 响应体与连接复用尚未在 Ohio 重验；预飞会读取 EIRA / BlockRazor credential 文件，`key_opened:false` 仅表示 probe_key 未读。
工作树提交后洁净；未合并、未推送、未执行 live 命令。
根验收补齐：离线 checker fake 对 BR eth_chainId 返回同一内部 HTTP400 哨兵，并断言 BR skipped、EIRA/rh_official PASS；runner 未修改。
checker SHA256 `528b17ea98c0471a7666465f5149f2c159b5e824582ef8992a09d88fe97058fd`；单次运行输出 `OFFLINE_FAKE_PASS`、8 calls、0 key/credential/sign/send；stdout `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r022-offline-checker-stdout.txt` SHA256 `1497c01af6e53eb2a4d9393dff6777c292bee882842bbf773a7f049d3f380e21`。
预飞包 5 个 bash fenced blocks 执行 `bash -n`：`bash_n=PASS blocks=5`；未执行包内命令。原67项套件 stdout 保持不变。
