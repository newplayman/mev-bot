[DONE] C019 AVAX独立S2离线全量验收（价格验证前）
时间：2026-10-13T12:10:21Z；medium77114/守护77578退出，REPORT/JOB/full_summary/full_txs存在，无commit。
- U26D离线job1680943已退出；实际读取exit.code=0、full.log输出sample3186/cyclic308/eligible278；11:55:47–48Z，nice10/3GiB；不是新的RPC采集。
- summary hash d91ad2108b8440b3a76019cd436063e44667fabc8d3985165c2e0a6fa5e1a67b；txs hash35a07f41a30c552a205cca60a3ee2a80bb56c74f80cc620754880c47a77b369d，与本地copy一致。
- 二级从3186行独立计数：308raw_cyclic，29cyclic_LP，1cyclic_native，0cyclic_missingtx，278eligible_before_price_suspect_validation；3186receipt均status0x1。
- 全候选LP158不等于循环LP29；全候选missingtx2878均非循环，不能说经济循环缺90%；excluded_or_unknown2908不能当真正priceSuspect统计。
- 6分卷29592日志/3186候选，配置range无越界；scope配置签名/缓存，不全链所有机会；WAVAX18decimal只是配置假设，价格尚未验证。
- 不给全窗USD净额或我方收益，仍UNKNOWN。S3仅冻结S2摘要/原506失败proof，不读取获批续跑后的可变缓存，避免前后阶段混算。
- 已派S3短汇总agy medium89525/守护90961；单独START获批续跑85566正在安全前置，研究采集器尚未向本线交付PID。
