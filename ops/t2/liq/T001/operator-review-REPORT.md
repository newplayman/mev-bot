[DONE] 独立 C3 operator 资金路径审查；真钱未就绪
审查对象：wt-liq-l1-c3 / liq/l1-c3 / a30666e970af2fe38bb7ae85a1d30f748271f9b7；当前干净。
命令证据：`git rev-parse --abbrev-ref HEAD && git rev-parse HEAD && git status --short --branch` → `liq/l1-c3`、上述 SHA、`## liq/l1-c3`。
文件 SHA256：operator.py `6601ed9c7b87d5d0ac94e53e4f6be392164ccdb0a961d8744c09e73ec511ca12`；operator_rpc.py `5a840c7c518ad2099c072296a186477e238e14aa2b8ebeabf7a01dcfcce3aa7b`。
定向 fake 抽查：`pytest -q tests/test_liq_wsnet_operator.py::test_dispatch_requires_due_and_matches_contract_event_emitter tests/test_liq_wsnet_operator.py::test_live_stop_before_and_after_send_is_observed tests/test_liq_wsnet_operator_rpc.py::test_send_transport_error_is_never_rotated` → `3 passed in 0.27s`。未跑全量、未连 RPC/SSH、未调真实入口。
P1（阻塞真钱）：operator.py:115-132/201-202 将 JSON 自报的 `user_live_authorized`、APPROVED/PASS 和同一 JSON 提供的证据路径+SHA 当授权；`network_send_authorized` 恒为 True。哈希只能证明文件内容一致，不能证明批准来源/身份或 PASS 结论可信。需接入可由一级/用户可信提供的批准依据并防止同一制作者自签自证；不预设必须 PKI。当前 CLI 仍拒 `--real` 且无 operator 运行入口，故尚未形成可直接启动的真钱链路。
P2（receipt/reorg）：operator.py:528-550、561-608 只核 receipt 字段与 CandidateAttempted/Transfer 日志结构，未以 `eth_getBlockByNumber` 核 blockHash 仍在 canonical chain，也无确认深度；随即写 RECEIPT 关闭预算预留。自身 verification_scope 已诚实标为 structural only，但不能当作抗重组的最终真实回执/对账证据。
P2（pool 来源/R-004）：operator_rpc.py:128-192 仅检查 JSON `verification_status=VERIFIED`、chain_id、声明的 capabilities/max_rps/RH-support；无来源绑定或实测证据引用验证。缺池时 fail-closed；若仅靠可编辑 JSON 的 VERIFIED 标记，不能声称 provider 能力已独立验证。每端点 `0<rps<=5` enforced，Alchemy <10% 是目标而非默认硬禁，符合 R-004 口径；当前共享池未见仍待一级/父核实。
P2（429/R-004）：operator_rpc.py:233-236 对 429 固定冷却 1 秒，读请求随即轮换；没有指数退避。发送路径只选一个 primary，429/transport outcome 不轮换、不重发，行为正确且符合 unknown-send 安全，但读池的退避策略未满足 R-004。
时序/金额核对：4663、runtime SHA、链上 owner/executorCount/白名单、pending nonce/余额均有 preflight；交易 `to` 固定为 manifest 合约、value=0，市场由合约固定校验；gas limit×gas price 有单笔 native 上界，持久 journal 按 executor/event 管理 nonce/K 和 native/USD 日预算，最多 K=3；due 前等待、迟发拒绝、STOP 在准备/派发前检查。未发现这些具体上界被忽略。
边界：`due_at_ns` 由调用层提供，模块只做 due/迟发检查，没有实现 25 秒预签名调度/chrony 时钟策略；当前也没有服务/CLI 集成。只能继续离线集成与 fake 验证，C3/真钱尚未 READY。
仍禁真钱运行、部署和充值；本审查没有读取密钥、签名、发送、广播或生成 approval/pool 配置。
