# G-E: G013 条件越线观察与实测报告

- **执行基线与区块**: 2026-10-11T06:16:29Z; ETH #26167355 (`0x67d5...1062`); Base #52455015 (`0x9664...b250`)
- **外置产出路径**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ge_g013_crossing/out`
- **两样本最新状态与健康因子**:
  - **ETH ynETHx/msETH** (`0x14bC...4550`): 抵押 700 ynETHx, 借款 701.59 msETH; IRM利率 8624796058 wad; [onchain_settled] HF=1.002492, [accurate_accrued] HF=1.000632 (预测: 10-12T01:58:35Z, 窗口: 10-11T22:58:35Z–10-12T04:58:35Z)。
  - **Base USDe/USDC** (`0x6075...2b72`): 抵押 372.6k USDe, 借款 340.5k USDC; IRM利率 1346814335 wad; [onchain_settled] HF=1.001374, [accurate_accrued] HF=1.001374 (预测: 10-22T23:58:43Z, 窗口: 10-22T20:58:43Z–10-23T02:58:43Z)。
- **网络与预算指标**: 基线消耗 30 HTTP (含旧14累计, <=100), 总预算 <=10000 (ETH/Base各<=4500, 初始<=1000); 每次dispatch均事前查预算 (防999/9999越界); <=0.5rps; 等待期间零RPC; 429立即中止并通知。
- **原始数据与事件审计**: 完整响应body外置持久化于 `bodies/<sha256>.body`; 校验response_id拒绝mismatch; 官方EventsLib严格解析 (WithdrawCollateral之caller在data[0:64], onBehalf在topic2); 日志扫描遇gap不跳步已证cursor; 净利标记为 **UNKNOWN**。
- **调度启动命令 (父验收后挂起)**:
  - `nohup python3 tools/onchain_research/gen_ge_g013_crossing.py --mode schedule > /Volumes/My\ Passport/Local-Migrations/onchain-research-data/gen/ge_g013_crossing/out/schedule.stdout.log 2>&1 &`
  - 启动生成 `armed.json` (记录PID/窗口/源码SHA), 硬结束 2026-10-23T03:05:00Z; 跨重启不重复执行已完成窗口; 支持 `cancel.marker` 退出。

二级最终有界验收：source16/main19tests；新增16bodySHA/ID和2样本HF整数重算通过，旧14snippet不可验证但计入预算30。父有限小修dispatch预日志/孤儿计数、receipt绑定/429停止、accrued首次越线、缺gasUNKNOWN；未来事件覆盖、原生流/净利UNKNOWN。未作第三审；启动用外置固定SHA脚本，窗口前等待不RPC，结束/异常PID守护notify。
