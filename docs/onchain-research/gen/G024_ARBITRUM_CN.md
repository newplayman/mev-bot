# G-024 Arbitrum（离线修订）

> 一级裁决附注（21:40Z）：部分接受为有界诊断。循环闭合、失败交易费、请求 ledger 都没完成，净利和路线 = UNKNOWN；Arbitrum / Unichain / Ink 处理状态 = 证据待齐，不定档。

- 冻结标签沿用原件：2026-10-10 19:47:26Z–20:47:26Z；raw Swap 日志无 blockTimestamp，故真实边界时间 UNKNOWN。
- 原raw receipts SHA256：`a25e39baa3fd704bcff333f692b853d1b919fcb7fc1cb6872d2bce63515f3def`；logs/manifest SHA见外置 replay_manifest.json。
- 8,337 条日志、7,302 tx、575候选；冻结 SHA256(txhash+salt) 前300均 receipt join；本次RPC=0，历史RPC调用数UNKNOWN。
- 候选重放只复用保存的getLogs结果及清单；分页实际RPC请求日志缺失，连续区间标签不能单独证明请求执行。
- 原“50 cyclic”降格为50条余额盈余候选；确认闭环0，路线/池身份/可达净利均UNKNOWN。
- 样例1 `0x466fade4…41901584`：block 513612431/index32；gasUsed184086×effectiveGasPrice24742368=4,554,723,555,648 wei；l1Fee缺失，total fee UNKNOWN。
- 样例2 `0x7dac26a0…e40568a`：block 513615517/index2；257695×26742453=6,891,396,425,835 wei；l1Fee缺失，total UNKNOWN。
- receipt 的 gasUsedForL1=210 是辅助字段，不把它换算/冒充 L1 fee；raw SHA与逐笔复算见外置CSV/JSON。
- 抽样from签名者top1为28/300（9.3%），to top1为52/300（17.3%）；只按笔数，不代表金额份额。
- 原USD只属历史参考报价估算，非同块可卖价；raw token surplus、gas与net分列，net UNKNOWN。
- G015：证据待齐（不定档）；需验证池/顺序闭环、可卖报价及覆盖成本后重评；不按300笔外推整小时。
