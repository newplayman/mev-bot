# N007 XRPL 第二轮验收与升级

[ESCALATE] 排除案例金额通过，整表及零合格覆盖证明未通过。原提交d1176f28c0ab2df1891ad1204b53b0500f1666ed；nevm/n006-xrpl工作树干净；不导入其未验收代码或最终报告。

实际执行三级工作树的 `python3 tools/onchain_research/xrpl_verify_samples.py` exit0，三gzip SHA/hash/account/fee/status/XRP差分通过，日志 `ops/t2/nevm/N007/XRPL-T2-ROUND2-verify.log`。独立另从原始AffectedNodes重构IOU并查缓存价格时间，见 `XRPL-T2-ROUND2-independent.log`。

| 原始交易 | 已核金额与主体 | 认可范围 |
|---|---|---|
| 015B2DB5BA0A7C59E6958F4C1C41B256123C217CF39C0721B76D88220F471BD4 | r3ASEe1LLnhfCwrHKr4Cg6YS15t52S1MK5，fee13 drops；XRP -22100502 drops；USD/rKiCet8SdvWxPXnAgYarFUXMh1zCPz432Y +29.98116568785788 | XRP负差导致排除 |
| FD15D0F23B1EB42E52868EB106EEF4FFF205C683890E9D6D41FC3DD2DA6E8899 | 同账户，fee15；XRP +2496514 drops；RLUSD/rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De -3.3806251729251 | IOU负差导致排除 |
| 5052F523EEBA722C6340004E24912C5751607129A5C7B345673108FF137A246D | r3wKiNh21bQ4rw4LNHLm85WFNsK5kfnVrj，fee30；XRP +533 drops；SOL/rfmS3zqrQrka8wVyhXifEeyTwe8AMz2Yhw -0.0000070479750 | 该例对手方Offer为0，非合格套利 |

原gzip SHA依次5132180dccd556dc1efc057c8dfd052075b76333a870dbd4ddcddfe81162c656 / 09e3357874ff40aa98d6e33b7e30ddfc700da1e9584d93d433fc5ecad0afcada / 00842c62c073818279a9100326a69bb4320d4826ad2f879cce23d8501b18a01a。

仍未通过的代码证据（源工作树tools/onchain_research/xrpl_accounting_analyzer.py）：
- 第240–257行：所有成功Payment/OfferCreate的对手方Deleted Offer直接计fill，没有核实际数量消耗或排除未成交删除；AMM节点出现直接计swap，没有余额或执行证据。修订声称“真实成交”超过代码能证明的范围。
- 第142/166行记录found_account_root，第281–288行资格条件不检查它。其余未知资产字段只覆盖MPToken/MPTokenIssuance，不能据此保证完整全资产闭环；三unsupported交易也不能用0收入替代UNKNOWN。
- 第69–119行价格函数虽接收window_start_utc/window_end_utc，却未使用其校验bar。直接采用manifest.average_price_usd，既未证明其计算，也未严格对齐窗口。
- 实际价格24bars最后收盘1791565199999ms，窗口终点1791563262000ms；1bar包含窗口后的数据。“24根严格对齐”和“加权价独立验证”未证实，相关USD成本暂不采信。
- 样本核验脚本仅三例却结尾宣称整样本严格0，三例独立证据不能覆盖125863交易。IOU值只有打印没有目标断言，二级已另核三原例金额；并未因此证明整表。

该修订移除了首轮部分差分问题及路线不可能论，属于进展；尚不足以验收整表。N003全部严格总体字段仍UNKNOWN，原解析器输出0作为未验收提议保留。归属于“已识别空集合”的失败费0不代表真实套利群体失败费0。一级可裁决保留这种受限检测输出、重新定义覆盖目标或另开任务；本二级不再开第三轮。只读与资源硬线继续。
