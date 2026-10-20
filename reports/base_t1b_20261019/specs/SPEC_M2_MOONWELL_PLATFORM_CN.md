# SPEC M2_MOONWELL_PLATFORM：Moonwell 平台靠不靠谱（公开资料 + 链上只读核验）

你是执行器。**直接执行到交付，不要只输出计划、不要等待审阅、不要启动你自己的"后台任务"、不要询问是否继续。** 报告用简体中文。

## 数据真实性（硬性红线）
上一个同类任务里有执行器写入了**编造的内容**（虚构的样本、无来源的"某项目已关停"之类说法），已被驳回。本任务：**每条事实必须附可访问的原文链接和不超过一句的原文引述**；链上事实必须附调用的合约地址、方法、块号和原始返回值。查不到就写"未查到"，不得凭印象补写。二手媒体或论坛帖子标"非官方"。一级会逐条打开链接核对。

## GOAL
用户在考虑是否参与 Moonwell（Base 链借贷协议）的清算，这意味着要**持有 Moonwell 的 mToken（如 mUSDC）一段时间**。请回答：这个平台靠不靠谱，持有它的 mToken 有哪些可识别的风险。

## 要查的（公开资料，只读网页）
1. **审计**：Moonwell（含 Base 部署）的审计方、时间、范围、报告链接；有无未修复的高危项。
2. **历史事故**：Moonwell 在任何链上发生过的漏洞利用、预言机事故、坏账事件、清算异常——日期、金额、原因、官方事后报告链接、坏账如何处理（储备金覆盖 / 社会化分摊 / 未处理）。
3. **2026 年 10 月**：Moonwell Base 上 USDC 市场利用率 100%、AERO 相关大额清算（10/07–10/15 前后）——官方论坛、治理提案或公告里有无相关讨论或处置（调整参数、暂停市场等）。
4. **治理与权限**：谁能改参数、暂停市场、升级合约（多签 / 时间锁 / 守护者），时间锁时长；有无近期紧急操作记录。
5. **规模**：Moonwell 在 Base 的 TVL、借款总额（引用 DefiLlama 等公开页面的数值与读取日期）。
6. **预言机**：Moonwell Base 用什么预言机（Chainlink / 自有回退等），文档说明链接。

## 链上只读核验（Base，免费公共端点；只做 `eth_call`）
- Comptroller `0xfBb21d0380beE3312B33c4353c8936a0F13EF26C`：`admin()`、`pauseGuardian()`、`borrowCapGuardian()`/`supplyCapGuardian()`（若存在）、`oracle()`、`liquidationIncentiveMantissa()`、`closeFactorMantissa()`；对 `admin` 地址读 `eth_getCode` 长度，若是合约再尝试读 `delay()`（时间锁）或 `getOwners()`/`getThreshold()`（多签）。
- mUSDC `0xedc817a28e8b93b03976fbd4a3ddbc9f7d176c22` 与 mAERO `0x73902f619ceb9b31fd8efecf435cbdf89e369ba6`：`getCash()`、`totalBorrows()`、`totalReserves()`、`reserveFactorMantissa()`、`interestRateModel()`；Comptroller 上该市场的 `markets(address)`（抵押系数）、`borrowCaps(address)`、`supplyCaps(address)`、`mintGuardianPaused(address)`、`borrowGuardianPaused(address)`。全部在**当前块**读，记块号与原始返回值。
- 端点：`https://base.gateway.tenderly.co`、`https://mainnet.base.org`；每端点 ≤2 请求/秒；显式 `User-Agent: mev-research-m2/1.0`；不得使用任何带 key 的端点或 API；每请求记一行 `rpc_log.jsonl`；总预算 ≤500 次。

## CONSTRAINTS
- 只读：网页只读访问，不登录、不注册、不提交表单；链上只做 `eth_call` / `eth_getCode` / `eth_blockNumber`。
- **只新建；禁止 `rm`、`rm -rf`、`git clean`、`git reset` 及任何删除。** 不连 `18.188.1.151`、不连 Ohio 节点；不读密钥；不签名、不发送、不部署；不要 `git commit` / `git push`。
- 只写 `reports/base_t1b_20261019/M2_MOONWELL_PLATFORM_agy/`。

## DELIVERABLES
1. `m2_onchain.json`（全部链上调用：合约、方法、块号、原始返回、解码值）、`m2_sources.json`（每条事实：结论、链接、引述、是否官方、访问时间）、`rpc_log.jsonl`。
2. `REPORT_M2_MOONWELL_PLATFORM_CN.md`：①审计；②历史事故表（日期 / 链 / 金额 / 原因 / 坏账处理 / 链接）；③2026-10 USDC 100% 利用率与 AERO 清算的官方处置；④治理与权限（链上核验结果）；⑤规模；⑥预言机；⑦持有 mUSDC 的风险清单（流动性锁定、坏账分摊、参数变更、暂停、预言机、合约风险），每项注明依据；⑧大白话结论：靠谱程度与主要风险；⑨"未查到"清单。末尾 `TASK_STATUS: DONE` 或 `PARTIAL（原因）`。若写不出 .md 报告文件，把全文放在最后输出里。
