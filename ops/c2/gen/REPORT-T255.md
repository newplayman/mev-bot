[ESCALATE] T255 T253独审部分接受/运行接线拒；一级已裁fix2

- 2026-10-15T20:54:34.649484+00:00：61557已退出，独审完整报告/RESULT/SAMPLES齐，567.29s；固定driver原输出92/92、0fail/err/skip/network、exit0，独立WT HEAD95d456a18/干净。
- root小量核查：18个SHA匹配，完整diff恰12文件、防删调用新增0；3真实市场12个feed getter原件SHA与地址逐项匹配12/12，仍UNKNOWN（缺vault/scale）。4合成算例明确synthetic，不作真实price核验。ROOT-ACCEPTANCE仅这些机械事实；最终范围以ROOT-FINAL-QUALIFIED为准。
- 拒独审整体PASS：--scheme-a-rpc-path paid只选cap12，candidate_loop:888实际默认pb.BudgetedRpc(publicnode)，pipeline:1434/1542/1663仍公共sharedgate。root实际调用candidate_loop、仅拦截transport构造，paid标签仍构造https://base-rpc.publicnode.com；STOP在stage生效/0网络/0生产写/exit0。证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t255-route-proof-t5o0klq5/RESULT.json。
- 吞吐另列：热mock10报价请求0.010s不含真实限速；pipeline现1rps单10报价dispatch跨度下界9s>6s（未计批读/网络），不能据mock称可达。独立报告的R1运行PASS不采。
- 一级已采信并交原sonnet fix2 R4/R5/R6；保留回归/公式/根路径已证内容，不改源码不第三派作者，fix2冻结后按第二轮非作者high审。s0_pipeline仅客户端选择点获一级加白名单，不默认扩大。
- T254采集62708仍在途，已有collector/mock输出，真实raw/费用待验。未据脚本存在称采齐，不额外发RPC。
- T256验证窗口方案已备，待fix2+raw齐后补具体manifest/请求上界交一级，尚未开物理窗口/未启生产。
