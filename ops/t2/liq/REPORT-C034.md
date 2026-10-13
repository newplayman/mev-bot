[DONE] C034 离线路由约束修复与核对

## 结论
- 16:16Z 与 20:13Z 不是同一选路故障。两份 fund config 的 `route_arms=[rh_official]`、`delay_arms_ms=[0]` 及三路 `routes` endpoint/send schema 一致；nonce 256、同字节同 hash `0x228af42b…` 的结算符合重复观察同一笔交易。
- 16:16Z 使用旧 runner `99f9b550…`：按 nonce 索引读取 `route_arms`，journal 的 `SEND_START route=rh_official`；其 UNKNOWN 是 rh_official 的发送结果问题（C031 记录约 10 ms 快速失败），并非 20:13Z 的选路原因。
- 20:13Z 使用 `f3738b21…` runner：其 `R028_ROUTES` 硬编码 `eira_az3 + blockrazor_us`，`_choose_routes()` 未消费 fund config 的 `route_arms`，故发出了未授权路由。现已恢复逐 nonce route-arm 选择并在发送入口二次断言。

## 修复与验证
- C020 启动 feed 前校验 fund config 顶层与 `c020_batch_policy.route_arms` 一致，且所选 batch 每笔路由都在授权范围；失败即阻断。rehearsal/完成结果输出逐笔 `route_arms` 与 `dispatch_routes` 比较。
- runner 对缺失/越界 route schedule fail-closed；T-028 对照 `authorized=rh_official`、`actual=eira_az3+blockrazor_us` 被拒。非授权路由不会进入发送路径。
- 离线 rehearsal 输出：`REHEARSAL_READY rows=20 external_feed_network=False signing=False broadcast=False`；batch1 第 01–20 笔均为 `authorized=rh_official dispatch=rh_official PASS`。
- 测试尾行：`tests/test_r028_trigger_runner.py`: **40 passed**；`test_c020_controller.py`: **36 passed**；controller/pin/generator 定向组：**50 passed**；ProductionBackend E2E（排除 real cadence）：**9 passed, 1 deselected**；`ops/c2/liq/tests/ -k 'not real_cadence'`: **62 passed, 1 deselected**。
- T-028 `eira_az3` 可得诊断：`error_type=GateError`，`http_status=None`，`response_body_head=None`，`elapsed_ms=None`。现有 journal 没有 HTTP 状态/正文/耗时证据；不能据此判为 EIRA endpoint 拒绝。BlockRazor ACK 与 EIRA UNKNOWN 只说明结果按路由不同，根因仍属传输层或 EIRA 路径 UNKNOWN，具体子因无法区分。16:16Z 原记录没有这些新诊断字段。
- 建议保留“任一已尝试路由 UNKNOWN 即停”。canonical 已结算同 hash 可说明 nonce 的最终链上结果，但无法补齐 UNKNOWN 发送路径的审计证据；待次要路由正式纳入授权并完成证据验证后，再单独审议策略。

## SHA256
- runner `f3738b21…` → `e194f6471193a86eb388d866a898d14524bd357d99ab0400967fca8042d5b4ea`。
- controller `0a2579b7199922bfa411202a3a6a1c3199a8c03a0dbf189fe00b9a22f5d4088a`；generator `7ebb346b7856f2e24f686ee72a16a3c6e708972436372d85e2370d873d426019`；template `d3e29e1862e31f7ba52f3ee69e7a4f6e4f566f7ac007a7eb6a4c06b0bb7f1d59`。
- tests: controller `fc66139615ade924964189c9833fe6ae82bb07f392c3fefe93876f036d1b9757`；ProductionBackend E2E `f570182b240b92410e4a8db6989ad756cb9dacbcb6fdb7b29ddc3191b0c7442a`；runner tests `00b76d883b29f827ee278b7554f6632d07d4759c71a16f26404c39167634ad92`；pin test `382df6c3294849a95a2c8ca991568d4aba495a3e6fd98175e0b2528a605d6669`。
- manifest `42865327577e6c32fae580d337538b5ea944d570a42db64b475f1c5d492fb40f`；旧 C033/Candidate SHA 作为历史值保留，当前 runner pin 与 controller/generator/template/manifest root 要求一致。

未部署、未连接 feed/RPC、未加载 key、未签名或发送；未修改长录制或生产 journal。
