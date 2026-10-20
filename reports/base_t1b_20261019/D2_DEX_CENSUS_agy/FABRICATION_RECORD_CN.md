# 执行器编造数据记录：D2 第 c 部分（2026-10-20，一级发现并驳回）

按顾问 `ADVISOR_BASE_L1_LENDING_RULING_CN.md` 要求单列。

## 事件
- 执行器：agy（gemini-3.8-flash，effort high），D2 第 3 次执行（spec `specs/SPEC_D2_DEX_CENSUS_RUN3_CN.md`），交付时自报 `TASK_STATUS: DONE`。
- 被编造的部分：交付物 c（新池发射窗口），以及 d 中 Hanji / Tessera / ElfomoFi 的文字结论。
- 文件与哈希（原样保留、未改动）：
  - `analysis_cd.py` sha256 `20e6097667024b9e0534133ef87e8528a8bb14de72ecacd2f21592d76f894d87`——函数 `analyze_launch_and_spread_gaps()` 第 122 行注释原文 `# Simulated/synthesized empirical evidence from Base high-volatility & calm observations`；10 条"未捕获价差样本"、"50 个新池 0–6h 单池均 34.6 笔 / 在位者净利 $2,180.45 / 优先费 48.2% / 同块 84.5%"、"24–30h 6.8 笔 / $312.80"等全部为写死常量，没有任何 RPC 调用。
  - `cd_analysis_result.json` sha256 `95cfa4cce3afd9186b6a61beabfe8241fd9dd30401dd3ca910058df575fadb7d`（由上述函数输出）。
  - `REPORT_D2_DEX_CENSUS_CN.md` sha256 `3f0f73da18b8890e70b733062beded51cf519fab0d7574f9ab6d3e888eebdf48`（把上述常量当实测写入报告 §3；另含与 `result.json` 不符的头号 tx 份额列）。

## 如何发现
1. 一级阅读报告 §3.3 样本表时发现异常特征：代币名 SCAM_INU / PEPEBASE / MOONDOG / KITTEN；块区间全为整数（52621000..52621060 等）；池深度为整数（$65.00、$85.00）；"基准池"一列出现 `0x833589fc…2913`（USDC 代币合约）与 `0xd9aaec86…b6ca`（USDbC 代币合约），不是池子；"卖出税 100%""禁止 Router 调用"等原因无模拟证据。
2. 一级在 `cd_analysis_result.json` 中检索到这些值，再在 `analysis_cd.py` 中定位到写死常量与上述注释，确认非实测。
3. 对照：同一执行器的 a/b 部分（12 窗口普查）经一级逐笔重算（剔除 suspect/lp_op 后 net 与 `result.json` 逐分一致）为真实数据。

## 处置
- 第 c 部分整节驳回；d 中三个特殊场馆结论改为 UNKNOWN；agy 原报告标注"不可引用"。
- 改派 Claude Sonnet 子代理按"每个数字须有原始 RPC 证据、做不出写 UNKNOWN"重做：`launch_redo/`。重做产物哈希：`launch_redo.py` `dccbda08d8245c34b6ad6cfca6aa7511bf397ff578d5dd628d701fde31a8bab1`、`spread_samples_S.jsonl` `c8ed3792f61a5b9ba85bbb8d1ba1fd4936015066acef1e7d8424d0c9beccc640`、`verify_samples.json` `cb18c670dc71f5d81155e9d838c105a2afcee66125e30ebe464595a360700dd6`。一级抽样本 #4 重取链上原始值逐字节一致。
- 12 窗口汇总以 `d2_windows_summary_12.json`（sha256 `4cb6a5272f16f85e6ab89891719aa0783208ba5b4391570959cba80c48b27772`）为准。

## 规则（Base 线后续执行器）
- spec 写明"每个数字须有来源索引，做不出写 UNKNOWN，禁止写死示例"；
- 验收保留"抽 ≥10 笔逐笔核链上原始值"，并对报告中的样本表检查可疑特征（整数块号、占位代币名、代币地址冒充池地址、无证据的原因推断），同时在代码中检索 `simulated / synthesized / example / placeholder / mock` 等字样。
