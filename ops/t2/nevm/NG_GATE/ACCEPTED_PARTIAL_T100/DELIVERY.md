# NG_GATE Sui gate evidence delivery

结论：闸门②真实首次 HF<1 → liquidation checkpoint 延迟为 UNKNOWN。NF/NG1/NG2 raw 没有足以将同一 borrower 在事件前后重建的历史 obligation/object-version、threshold/weight、债务抵押余额及当时 oracle 状态。没有把 Pyth 更新或 PTB 顺序换算成延迟。

闸门③仅对既有登记 PTB 样本计算：Suilend 40 笔中 4 笔有可识别 Pyth `pyth::update_single_price_feed` 调用，1 笔 command index 早于 liquidation，即 1/40；NAVI 40 笔中 12 笔有该调用，4 笔在识别到的 liquidation call 前，即 4/40。仅是预登记样本比例，不外推窗口总体。`oracle_pro` 调用未算作 Pyth 推送；VAA publisher 与本链 transaction sender 分列。

PTB sender 只表示该笔 tx 发起地址。Suilend 40/40 的已记录 event sender 与 tx sender 一致；NAVI 的 40 笔 PTB 登记未带 event actor，不能比较。两协议均无官方 registry/repository/docs 将地址绑定到 top actor 的证据，protocol-owned bot = UNKNOWN；高份额只说明地址集中度。

逐笔证据见 `sui_gate_samples.csv`。脚本 `tools/onchain_research/ng_gate_sui_gates.py` 离线复算；实际测试见 RESULT。NG2 000288 请求 payload 独立 SHA 为 `c3a286c138496531f7333f40be8f7be31c304cee3d9180252e9580034265c290`，raw manifest 记载为 `ca7aa407a163a6193a9266840100d83bcaf07d8ff79484c58f9bf35227128d83`，二者不一致；响应 body SHA 匹配 manifest。该处按实际 payload SHA 报告并保留差异。未新增网络查询，未触碰 NF/NG1/NG2 raw、NC/ND、采集脚本或配置。

判定矩阵：首次 HF 与延迟 UNKNOWN；同 tx Pyth-before-liquidate 为样本 1/40 Suilend、4/40 NAVI；updater tx sender distinct 为 Suilend 4、NAVI 10；官方 bot ownership UNKNOWN；完整 bonus/gas/net 与 $50/day 状态 PENDING NG1high/NG2high。本研究不启动 shadow。
