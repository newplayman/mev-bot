# N007-SOL 第一手会计核算与归因修订交付 (Round 1 修正)

- **提交 Commit SHA**：`79be84d0b5928a2b5ea492db7a34ccfe0ece4d07`（分支 `nevm/n006-sol`）
- **Git 状态**：工作树干净（nothing to commit, working tree clean），自研脚本与报告已提交，外部重数据未入库。
- **外部数据目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/n007_accounting_20261009_194304Z`
- **提议行路径**：`ops/t2/nevm/N007/SOL-row.json`（原子写入完成，状态 `PENDING_T2_SAMPLE_CHECK`，未改写 N006/N003）
- **核算终报**：`docs/onchain-research/nevm/N002_SOL_FINAL_CN.md`
- **机械性修复执行**：
  1. 修复多 Token 账户覆盖，按 `(mint, owner)` 累加；WSOL 与原生 SOL 统一等价核算（1 base unit = 1 lamport）；
  2. 调用栈按帧作用域严格隔离，仅计入 `Program <pid> success` 的真实 DEX Swap 帧（$\ge 2$ 笔）；
  3. 彻底移除无证据的“144 自有程序”断言，自有程序标记为 `UNKNOWN`，聚类严格以签名者（Signer/Fee Payer）为确权主体；
  4. 失败交易费用全额归集至失败 Signer 本身，消除任意赋值；
  5. Jito 小费严格通过 Signer 源地址向 Jito 账户的 System Transfer (Type 2) 密码学验真，未确权转账拒绝计入。
- **全量抽样与版本**：600/600 计划内 slot 完整覆盖（$\pi = 600/327330$）；710,063 笔交易（legacy 67.04%, v0 16.13%, v1 16.83%, UNKNOWN 0）。
- **核算结论**：严格合格套利 611 笔，合格签名者 127 个，失败交易 11,596 笔。样本已价毛利 $277.72，手续费/小费/失败成本 $149.00，净利 $128.72。
- **总体估计（含失败成本）**：日化点估计 $70,225.85/天（95% CI: [$-17,950.19, $189,525.09]）；去最大 1% 交易敏感性点估计 $-7,235.57/天（95% CI: [$-53,411.14, $23,601.14]）。
- **集中度与长尾**：Top 1 签名者 USD 份额 68.62%（笔数 1.80%）；$\ge \$10$/天签名者 38 个；单笔净利中位数 $0.0014 USD；低观测费用（0小费且基础费 $\le 5000$）22 笔（$15.28 USD，链下竞争标记 UNKNOWN）。
- **3 笔代表性样本独立复核**：脱离主程序，重开原始 gzip 区块校验 SHA256，累加 token 账户并重新验真 CPI 调用栈与小费，3/3 全量通过。
- **独立复核命令**：
  `python3 "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/n007_accounting_20261009_194304Z/verify_samples.py"`
