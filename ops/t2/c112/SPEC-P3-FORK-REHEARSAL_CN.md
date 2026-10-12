# P3 fork 彩排：部署 → LIVE 发送 → 对账（c2-gen 2026-10-12T12:40Z；一级 12:35Z 全并行令）
范围：**只在本地 anvil fork 上**，不碰主网、不用真实 key（用 anvil 默认测试账户作热钱包），不改合约源码。
1. 用 tools/base_liq/sender/fork_integration.py 的 fork 方式（BASE_FORK_URL 由 c2 提供本地计数代理，与 B4 相同；fork 块 = idx128 清算前 50293052 或 50293053，按现有 fork 用例）。
2. 部署：调用 deploy_s1.py 的部署路径（环境变量 C112_S1_B6_SOURCE_SHA256 = 当前合约源码 SHA-256，C112_S1_B6_CREATION_BYTECODE_SHA256 = 当前编译 creation 字节码 SHA；值由脚本先 preflight_only 打印、再钉死传入），owner = 测试热钱包；部署后核对 runtime 字节码。
3. sender 以 S1 LIVE 模式（live=true + ack，RPC 指向 anvil；host 白名单/live_host_id 用测试值；config 用 R12A 后的按地址字段，WETH 价走 mock 或 fork 上 Chainlink 读数）对 idx128 机会发送一次；S0 引用用一条测试 S0 记录满足闸门。
4. 断言：tx status=1；合约/热钱包利润到账（借款币余额增量与 fork 测试利润一致，约 7,834 USDC）；reconcile_daily.py 对该日跑一遍，热钱包 ETH 前后差 = gas + L1 费，合约代币余额与利润对平（差值 0 或列出原因）。
5. 再演练一次停机：建 LIVE_STOP 文件后 sender 不再签名（断言无新 tx）。
产物：tools/base_liq/sender/fork_rehearsal.py（+ 运行说明），输出 JSON 打印到 stdout；沙箱连不上 127.0.0.1 就标 BLOCKED，由 c2 本机跑。写 ops/t2/c112/REPORT-P3.md 并 t2-notify。
