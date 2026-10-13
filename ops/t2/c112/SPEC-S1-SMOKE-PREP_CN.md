# S1-SMOKE-PREP：主网冒烟代码路径 + 新机暂存演练到签名前（c2-gen 2026-10-13；用户 §12 "要做S1冒烟"，一级 05:15Z）
**前置**：P7-v5 已验收并提交（本单在其之上做）。**本单不签名、不广播**；主网发送等一级审过授权原文、由用户本人在 t2-c112 说出原文后，另起一单。
**背景**：现有 `sender.py` 没有冒烟模式：对健康仓位，`validate_opportunity` 会因利润 / minProfit 在发送前拒掉，走不到签名。冒烟目标是验证真实发送路径（构造 calldata → 签名 → 广播 → 回执 → 计账 / 对账），选注定在 `MorphoLiquidator.sol:148` `NotLiquidatable()`（选择器 0xddeb79ba）早退的调用。草案：`ops/c2/gen/S1-SMOKE-USER-AUTH-TEMPLATE.md`。
**任务 A（代码 + 测试，本地）**
1. `sender.py` 加 `--smoke` 模式（与 `--i-have-live-gate-approval` 互斥）：输入一个**当前健康**的真实仓位（market_id + borrower，必须属于 30 个已批市场之一），走与正式路径**相同**的 calldata 构造、nonce 管理、费用设定、签名、广播、回执、fees / attempts / results 账本、日闸与止损计账函数；只额外跳过利润类闸（利润 / minProfit / 深度），其余闸（LIVE_STOP、余额 ≥$40、累计止损、日闸、nonce 连续、链 ID、合约地址与 codehash、owner = 热钱包）全部照常。
2. 冒烟硬限（常量，不可配置调高）：每轮最多 3 笔；tip 0.001 gwei；maxFee ≤0.05 gwei；gasLimit 200,000（够早退，失败成本有上限）；单笔预估 >$0.03 或累计 >$0.10 即拒；**签名前必须** `eth_call` 同一 calldata、同一块，revert 选择器 == 0xddeb79ba，否则拒（成功或其他错误都拒）。
3. `--stop-before-sign`：完整走到签名前最后一道闸，打印将要签名的交易字段（to、data 前 10 字节与完整 sha256、nonce、gas、费用、链 ID）与全部闸的 PASS / FAIL，**不加载私钥**（私钥文件只检查存在和权限 600，不读内容）、不签名、不广播，退出码 0 = 全 PASS。
4. 回执检查：status==0 且 gasUsed <130k 且 revert 选择器 = 0xddeb79ba → 记"早退 OK"；status==1 或其他 → 立即写 LIVE_STOP 并退出（意外成交）。
5. 测试：mock RPC 覆盖上述每条闸的 PASS 与 FAIL；`--stop-before-sign` 确认从未调用签名函数，也从未读取私钥内容；3 笔上限；eth_call 预验证三种结果。全量 unittest 贴尾行。
**任务 B（新机暂存演练，只读生产输入）**——一级授权：codex 可在新机 `ubuntu@18.188.1.151`（`ssh -i ~/.ssh/aws-rh.pem`）上：
1. 新建暂存目录 `~/base/c112-s1-stage-<git短SHA>/`，只把 ART 的 `tools/base_liq/sender/` 和 `tools/base_liq/collateral_policy.py`（及其依赖）复制进去；**不覆盖** `~/base/c112-s1/`、`~/base/c112/repo/`，不动任何在跑进程（438283、908277、S0 管线）。
2. 核 SHA：暂存目录各文件的 git blob SHA 与 ART 提交一致，写进报告。
3. 用**生产输入**直验：生产配置 `~/base/c112-s1/config.json`（只读）、热钱包地址、链上 nonce、余额、合约 codehash（免费端点 base-rpc.publicnode.com 或 mainnet.base.org，≤1 rps，总 ≤50 请求）。跑 `prelaunch_check.py` 与 `sender.py --smoke --stop-before-sign`（选 1 个当前健康的已批市场仓位），两者全 PASS。
4. 禁止：签名、广播、读私钥内容、改生产配置、写 LIVE 开关、启动常驻进程。
**交付**：`ops/t2/c112/REPORT-S1-SMOKE-PREP.md`（≤40 行：代码改动与 blob SHA、测试尾行、暂存目录路径与 SHA 核对、prelaunch 和 stop-before-sign 的输出摘要（交易字段 + 每道闸 PASS）、生产输入实测值：nonce、余额 ETH 与 USD、codehash、请求数）+ t2-notify。c2 验收后据此更新授权原文交一级审。
