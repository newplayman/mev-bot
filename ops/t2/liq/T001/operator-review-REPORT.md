[DONE] P1/P2 定向复审：operator 模块有限范围通过；完整 C3/真钱仍 NOT_READY
对象：wt-liq-l1-c3 / liq/l1-c3 / `85d1b9cdf05cb556ce98736642b966602e2429ca`；`git status --short --branch` → `## liq/l1-c3`。
SHA256：operator.py `edfbe71e8a03396b0bb859d9d8ee5b1e814ffcce4ae50b2c0dae96984dd57e27`；operator_rpc.py `6ecd59c4d36b3b178c29856a211fe5d6b8d82d0e81f219833174f0d76443f104`；operator_plan.py `84ed529ffb2866826ab7339a9c5598feb7b94d71c24949c9064b0b5df11a445b`。
负例抽查命令：`pytest -q tests/test_liq_wsnet_operator.py::test_authorization_defaults_deny_and_requires_external_binding tests/test_liq_wsnet_operator.py::test_receipt_requires_canonical_block_and_confirmation_depth tests/test_liq_wsnet_operator_rpc.py::test_pool_self_report_cannot_change_after_external_hash_pin` → `3 passed in 0.23s`。
授权：默认 deny；发送授权需 runtime ack、独立传入 Level-1 record 路径+受信 SHA，record 绑定 manifest 与 C1/C2 hash；manifest/evidence/record 每次复核完整性，负例确认缺 ack/外部引用拒绝、运行中变更撤权。有限 PASS 依赖用户/一级从审批 JSON 外可信提供 pin 与 ack；库本身不证明调用者身份。完整真钱入口未接线，不能把此模块 PASS 当放行。
receipt/reorg：receipt blockHash 对照 canonical block，读链头算确认深度，再二次核 hash；不匹配/深度不足为 UNKNOWN。测试观察到 `UNKNOWN_REORG`、`UNKNOWN_CONFIRMATIONS`，journal 记 UNKNOWN，保留 RESERVED 活动状态及 nonce/budget/event 锁，不自动重发；仅在设定确认深度后结算。
pool：外部 pin pool 与 measurement evidence SHA，校验 chain/provider/method/rate 声明彼此一致、端点≤5 RPS。未提供真实共享池及外部受信测量证据，本轮仅验证 fake 负例；外部 pin 不等同于本审查现场实测服务商能力。
429：共享文件 ledger 保存逐 endpoint 指数 backoff，连续 429 递增且跨重启；read 可在其他未冷却 endpoint 间轮换，send 只选一个 primary，429/transport 不换端点不重发。未连公网。
25s dry-plan：`plan_presign_window` 将 lead 固定 25,000ms、offset 超限或错过窗口拒绝；dispatch 自行读取 clock-offset/STOP，不接受调用者 `now`。定向 dry-plan fake 通过。zero-send CLI stdout 实测含 `status=WAIT_UNTIL_PRESIGN_WINDOW, broadcast=false, network_access=false, live_readiness=NOT_READY, operator_started=false`；使用过期 target 时 stdout 为 `NOT_ACCEPTED / missed the 25-second pre-sign window`。
限制：CLI 只做零网络计划，当前旧 `--real` 仍拒绝；真实 operator 用户入口、受信配置注入、chrony/feed 调度和 BlockRazor RH 路线仍缺。故可继续离线工作，完整 C3/真钱未 READY。RPC/SSH/密钥读取/签名/广播=0。
