# G-024 三链汇总（冻结原件离线重放）

> 一级裁决附注（21:40Z）：部分接受为有界诊断。循环闭合、失败交易费、请求 ledger 都没完成，净利和路线 = UNKNOWN；Arbitrum / Unichain / Ink 处理状态 = 证据待齐，不定档。

- 修订不扩窗、不新增链、不发RPC；pipeline：`tools/onchain_research/gen_g024_replay.py`，原始数据只读。
- 输入：原Arbitrum/Unichain/Ink raw；新逐笔case、CSV、重放manifest位于外置 `gen/g024/luna-medium-result/`。
- 重放候选数：Arb 575→300；Uni 27→27；Ink 303→300；receipt join分别300/27/300，无缺失。
- 旧余额盈余候选：Arb50、Uni0、Ink93；全部不构成已验证路线。确认闭环样本均为0；其余候选不等于零机会。
- 事件签名/ABI与池部署未由官方资料核验；不据topic或地址猜认池，故路线未知。分页请求ledger缺失，连续区间标签不作实际分页证明。
- from/to top1仅有样本笔数份额（Arb 28/300、52/300；Uni 5/27、6/27；Ink 79/300、79/300）；金额分母不具可比证据。
- 费用逐receipt按gasUsed×effectiveGasPrice计算；有raw l1Fee时相加，无则UNKNOWN。gasUsedForL1不视为L1费用。
- 两条Arb样例block/index/gas：513612431/32/184086；513615517/2/257695。两条Ink：58166307/1/354191；58163667/10/345463；精确单价与费用见各链页。
- Uni样例交易receipt原始费用复算；所有样例均因池身份/资产方向证据不足而归UNKNOWN，不宣称闭环。
- from为签名者，to为recipient分开计数；抽样receipt内份额不代表市场份额，含负数的历史USD结果不作为收益结论。
- 价格源为窗口中点历史参考报价，非同块可卖价；融资、退出、失败成本、可达net与infra成本覆盖均UNKNOWN。
- RPC预算：本次0；原始采集请求数无法由本交付核实，历史总数UNKNOWN，不能声称预算审计完整。
- G015：三链均证据待齐（不定档）；保留免费低成本观测，取得路线、可卖报价及成本比证据再评估；不按样本年化。
- 原始窗口只覆盖一次冻结小时，未验证V4资产/池身份、失败交易全覆盖或生态竞争全貌。
- 测试针对精确receipt费用、缺字段传播、样本守恒及路线未知边界；命令与SHA记于T2报告。
