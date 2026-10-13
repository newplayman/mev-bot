[DONE] P1代码R2两轮部分接受，小修后30tests/OK；stage准备接续（2026-10-13T13:27:25.209424+00:00）
- R2 source4e2e446b实核，二级30/.243s通过；188calls84488B真实Gate mock2s408→42376B×2/188decoded、原限速模拟5.20s；每poll HB已核实际run。
- 二级3line补现sockettimeout与rawIO失败显式stop，小修后30/.227s；最终a01d5f40/SHA c4857881…ebf7和test82589478复制ART，研究部分接受未部署。
- whole-block输出事务/完整hash校验/旧c158逐行等价未证；event统计改tx，不把局部成功当生产PASS。两轮收口，不第三轮。
- stage准备medium47762/守护48620在跑：只写前台root可审driver，不RPC/长后台；研究660s/2000PRE/共享原限速/独立headreceipt/RSS300。S0 high37599/38026并行。
- 两机30min稳定<150仍UNKNOWN，deadline10/14 00Z保持；生产未启停/资金未触。详情REPORT-OBS-PERF-P1-CODE-R2-ACCEPT.md/外置raw。
