[BLOCKED] L1 timer frozen timing review
快照：2026-10-09 09:36:14 UTC；wt-liq-l1-timer HEAD=78f931c10947668e17125cef849afa567b5cbda7；工作树clean；本轮无RPC/SSH。
抽查测试：`test_prepares_intent_before_due_with_rpc_nonce_when_adapter_nonce_array_empty` 与 `test_due_time_simulation_rechecks_live_stop_and_quote_age_before_eth_call`，`2 passed in 0.19s`。
关键修复成立：默认prepare lead 25s（`cli.py:535-537`）；nonce array空时在prepare期读取transaction_count并按nonce签名（`cli.py:217-239`），仅返回值内存留raw（`:265-269`），due调用不再读nonce（`:299-324`）。
due顺序为max-lateness检查、LIVE_STOP、quote expiry，再写would_dispatch并eth_call（`cli.py:444-472,299-324`）；LIVE_STOP还在签后复查（`:239-240`）。广播边界永久拒绝（`safety.py:168-170`）；eth_call无revert统一UNKNOWN（`simulation.py:98-104`），终态不记实际费用（`cli.py:472-483`）。
恢复路径认出signing/intent后写UNKNOWN终态并不重放（`cli.py:92-117`）；guard持久化nonce_by_slot与pending attempts（`safety.py:102-106,146-165`），不同attempt经slot游标分配nonce（`timer.py:122-124`）。
时序余量需条件化：单签名账户首次prepare最多owner+executor+count 3次runtime eth_call，再加各attempt一个nonce查询；3个attempt共6 RPC。默认0.3rps仅节流间隔约16.7s，加RPC响应后距T*最多约8s余量；不能保证25s准时。R004允许单endpoint≤5rps；将eth-call与共享budget配置提高后，节流占时约1s（还需网络响应余量），本轮未测。
[BLOCKER] worst-case预留写入`spent_by_day`，无任何释放路径（`safety.py:62-80,108-115`；终态`cli.py:52-64`只移pending/保存）；跳过、过期或UNKNOWN后预算仍被计作spent，虽未伪造fee_usd，却会永久占用日预算并混淆预留与实际成本。应分离reserved/actual，终态释放预留，实际费用保持UNKNOWN/仅凭receipt记账。
有界风险：due只在进入try前再次查lateness，`simulate_prepared`内先落would_dispatch再经共享rate gate发eth_call；排队后可能超过250ms阈值（`cli.py:464-472,299-323`）。此RPC不广播，但日志时间代表would时间，不是请求完成时间。
结论：nonce空数组、STOP/quote expiry、无重签、零广播、void=UNKNOWN经两项测试支持；预算预留永不释放为必修项，默认0.3rps下25s lead无确定余量；本轮仅源码+两测试，无链上证据。
