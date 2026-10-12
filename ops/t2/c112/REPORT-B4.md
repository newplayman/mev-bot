[BLOCKED] B4 时延路径完成；idx128 fork 集成因沙箱缺少 BASE_FORK_URL，已交 c2 复跑。

- sender 启动时校验 chain 并预热 nonce、余额、baseFee、日 gas 预算；后台线程持续刷新 nonce/余额/预算。信号携带的 baseFee 更新内存缓存，后台 HTTP baseFee 不覆盖信号值。
- `submit_fast()` 从机会入口到广播返回不做预取 RPC；路径为缓存/内存闸门、编码、签名、广播。签名与 nonce/预算预留由提交锁串行化；去重缓存启动时预载。收据轮询安排在整批机会提交之后。
- 时延测试：`cd tools/base_liq/sender && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_sender.py`：8/8 PASS；mock 断言调用顺序 `encode → sign → broadcast`、`sender.rpc` 零调用，实测 `opp_to_send_ms=0.122`（低于 5ms）。
- Anvil fork 集成脚本：`tools/base_liq/sender/fork_integration.py`，固定 Base fork block 50293053；本机 Anvil 部署 MorphoLiquidator，sender 发送 idx128，并断言 status=1、利润在 4,480–8,320 USDC。脚本只接受 `BASE_FORK_URL` 指向本机 counting proxy，避免把代理凭证放入 Anvil argv。
- 阻塞证据：`python3 fork_integration.py` 输出 `BLOCKED: BASE_FORK_URL is unset`，退出码 2；本轮未尝试外部 RPC。B2 的 idx128 fork 验收仍为 c2 记录的 7,834 USDC、回测 6,441 USDC（+22%）。
- 编译：`forge build --out /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-out --cache-path /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-cache` 退出码 0；有既存 unsafe-typecast lint warnings，无编译失败。Python AST 与 `git diff --check` 通过。
- 请 c2 在提供本地代理 `BASE_FORK_URL` 后运行 `cd tools/base_liq/sender && python3 fork_integration.py`，回报部署 gas、sender gas、利润和 status；B5 排队待 B4/P2 后处理，本轮未开始。
