# G-003 执行器复盘报告（Worker Report）

## 1. 任务背景与执行目标
- **任务编号**：G-003（INBOX: RH public rewarded functions and US-stock market opening discrepancies）。
- **执行环境**：工作树 `wt-gen-g003`，独立分支 `gen/g003-bounty`。
- **安全与合规**：
  - 严守只读原则（未发送交易、未持有私钥/钱包、未连接 WS/Feed、未登录远程节点）。
  - 请求频率受控：RPC 速率严格 ≤0.2 rps，优先使用 Pocket 归档节点（`robinhood.api.pocket.network`），遭遇 429 实行指数退避。
  - 数据与临时抓取目录隔离于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g003/`，环境变量注入 `PYTHONDONTWRITEBYTECODE=1`。

## 2. 执行步骤与核心命令（Exact Commands）
1. **合约字节码与函数选择器抓取**：
   - 抓取 Staking（`0xb078cc...`）、TWAP（`0x929631...`）、wsNET（`0x63C126...`）、sNET（`0xb773ec...`）、NET（`0xca9c78...`）、Treasury（`0x04822e...`）、Distributor（`0x79e71f...`）字节码。
   - 解析 87 个函数选择器，利用 OpenChain 数据库逆向解析 ABI。
2. **底层字节码反汇编与执行路径静态分析**：
   - 分析 `Staking.rebase()`（`0xaf14052c`）：反汇编 `0xab6`、`0xce5-0xf50` 流程，确认无任何针对 `CALLER` 的资产转移指令；确认调用 `sNET.rebase()` 仅改变全网指数。
   - 分析 `Distributor.distribute()`（`0xe4fc6b6d`）：反汇编 `0x603-0x700`，确认入口包含强制校验 `require(msg.sender == 0xb078cc304a0b264c5f3680dc0488954accd02e87)`，外部调用必回滚；增发进入 Staking 池，调用者无赏金。
   - 分析 `TWAP.checkpoint()`（`0xc2c4c5c1`）：反汇编 `0x1ff-0x600`，确认仅在满足 1800 秒间隔时将 `pair.getReserves()` 写入环形缓冲区，对调用者无奖励。
3. **链上历史真实调用抽样核验**：
   - 获取 Staking 历史事件（`0x8d01b778...`）样本：
     - 交易哈希：`0x924687e3d75f00ea4226ea60e679632b0818610f74e798ca68fc78a5b1b0fe7b`
     - 区块：84018568
     - 调用者 EOA：`0x4f420164d86048db2b7392fc340803c3be3f6d52`，经由路由合约 `0xbafb00427a63f04933240deac1d41db66812c546`
     - 现象：在触发 `rebase()` 的同笔交易中利用指数跳变执行 V4/V3 现货 swap 套利；无协议直接奖励流入。
   - 获取 TWAP checkpoint 历史事件（`0x98f4dd54...`）样本：
     - 交易哈希：`0x7312cd22951a85bb19d9c18ef4adb3f3d04d4761ed26ae0d46e771f39043b1fe`
     - 区块：84051802
     - 调用者 EOA：`0xc23b4daf3af253568b3e64eafff590950ea3ebde`，直接调用 `0x929631b3...`
     - 现象：消耗 48,490 gas，无 transfer logs，调用者自费垫付 gas；协议奖励为 0。
4. **美股代币预言机与交易场所分析**：
   - 复用 T5 `feed_nvda.jsonl`（120 轮连续记录）：分析周末停牌（长达 52.1h 与 54.9h）及周日美东晚间（UTC 周一 00:00）首更行为；分析常规交易日开盘（UTC 13:30）后 30s 迎来首笔跳变（如 10-08T13:30:30，-0.59%）。
   - 检索 RH 链上交易场所（Uniswap V2/V3/V4、Ramses、Rialto Router 与 propAMM）：未发现任何任何人可交易的按预言机定价的公开场所（Oracle AMM/RFQ）。propAMM 设有严格调用者白名单限制。

## 3. 自动化测试与复用代码
- **测试命令**：
  ```bash
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tools/onchain_research/gen_g003_test.py
  ```
  测试结果：2 tests passed (OK)。
- **分析工具**：
  ```bash
  PYTHONDONTWRITEBYTECODE=1 python3 tools/onchain_research/gen_g003_audit.py "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw/feed_nvda.jsonl"
  ```

## 4. 判定与结论
- **公开有偿函数判定**：**证伪（FALSIFIED）**。协议中被假设为存在“bounty”的函数，其实际奖励均为 0（仅为内部会计增发或由套利者自费垫付 gas 维护）。
- **开盘预言机套利判定**：**证伪（FALSIFIED）**。由于不存在公开的 Oracle AMM 对手盘，无法利用预言机开盘延迟实现无滑点锁定套利。
