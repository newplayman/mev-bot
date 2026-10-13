# S1 主网冒烟授权草稿（待签名前暂存验收）

> 原03:1xZ模板已失效：旧blob、nonce=1与gasLimit=1000000均不可沿用。当前不构成广播授权，不提供可直接开批的原文。最终版本由暂存演练实测结果重钉，先报一级审。

已完成的前置：P7-v5独立验收提交 `2f95849a`，S1 106/S0 100，原始注册表静态闸30/30；cbBTC/weETH放宽，日闸$20/$30/$50，余额$40与−$10止损保留。

签名前暂存首轮已部分交付并BLOCKED：luna PID10769已退出；候选S1 114/S0 100独立复跑通过，29个暂存blob一致，但固定块eth_call/nonce绑定/完整发送路径未完成，代码尚未合入。详 `REPORT-C112-SMOKE-PREP-R1.md`。

| 冒烟约束 | 待审定参数 |
|---|---|
| 目标 | Base既有MorphoLiquidator合约，地址与codehash须直验 |
| 仓位 | 30个已批市场中的真实当前健康仓位，同一固定块eth_call精确revert `0xddeb79ba` |
| 笔数 | 单轮最多3笔 |
| 费用 | tip=0.001gwei，maxFee≤0.05gwei，gasLimit=200000；含L1数据费；单笔预估≤$0.03、累计≤$0.10 |
| 真实发送闸 | LIVE_STOP、余额≥$40、累计止损、日闸、chainId=8453、owner/codehash、nonce连续均须核实；生产开关不改 |
| 当前执行 | `--smoke --stop-before-sign`，不读私钥内容、不签名、不广播，输出逐道闸PASS/FAIL与交易字段 |
| 实盘异常 | status=1、gasUsed≥130000、非预期revert、预算超限、超时或账目不平即停，禁止自动重试 |

待填实测：最新/待处理nonce、余额ETH/USD、ETHUSD来源/区块、合约codehash与owner、生产配置SHA、全部sender依赖blob、calldata摘要、费用、RPC计数、prelaunch与签名前闸输出/退出码。

新增上游风险：C-OBS-STALL正在诊断。旧observer样本不得充当“当前健康仓位”证据，健康性需固定块链上直验；不把签名前暂存PASS当作LIVE条件已满足。

签名前演练若有FAIL/UNKNOWN，列出真实原因；不改配置、伪造余额、假nonce或移除停止开关来取得PASS。该阶段不需要主网发送授权；真实冒烟仍须一级审定后由用户本人在t2-c112当轮另行授权。

配置核查更正：指定的`~/base/c112-s1/config.json`不存在；正确合约地址的候选位于`~/base/c112/repo/tools/base_liq/sender/s1_config.live.json`，SHA256 `95628b0c7512412c2b77b43386a330371532b44d77e60e05e226451c53f6c756`，`live=false`、日gas配置仍$4。候选实际运行用途待核，不能改值制造PASS。冒烟mainnet.base.org首次`eth_chainId`403与publicnode receipt/archive403是否同源未证；RPC选型并入OBS-STALL-R2（agy medium PID42062）。
