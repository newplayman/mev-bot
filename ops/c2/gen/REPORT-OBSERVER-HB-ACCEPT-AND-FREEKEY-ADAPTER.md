[DONE] T079：限速补裁已落 spec 并交 t2；R7 实 PID 已核、FreeKey adapter medium 在跑；HB 二轮离线验收 ACCEPT，独立补丁待一级部署裁决。

实际 UTC 2026-10-14T04:52:06.542403+00:00。用户本会话补裁：S1 公共共享 ≤1rps 原样；observer keyed 独立 namespace 追平≤3.5/平时≤1.5，不计公共闸，S1 不用；公共/keyed dRPC 同族 429 暂停。两在途 spec 追加，不改代码/资金限额。
实 ps：R7 codex luna high 91099/guard90142 存活，独立 WT wt-c112-s1-smoke-r7@7db2d1bb，05:45Z交代码/06:30原文；不再沿 T078 的“待 PID”。真实 R5 fixtures 位置已核 REPORT-S1-R5-PREFLIGHT-ACCEPT.md：DATA/s1-smoke-r5-budget-20261013/r5-raw，0新增链请求。
FreeKey adapter agy medium2333/guard2329 存活，WT wt-gen-drpc-freekey-observer-adapter-20261014，05:20Z（尽量05:10）；纯 mock transport/真实主入口线接，冻结150行044d7d9e core。新 SPEC 与试跑计划已可审，不把核心16测试当真实主入口已PASS；收到交付后先防删扫描，再全測/独立复核。
HB high98049 已退出。源e8c1fbf7c1643f5fb0d7009634fbad039d585019c5da8e15a327487d5c7cafcc；testd8e2760d，19原始SHA已核。根独立17 tests/0.066s/exit0；原HB写失败虚gap与未来head假fresh两个反例在最终源均翻转exit0：成功block1001、fail0/gap0/cursor1001；未来head age=null/stale=true/fresh=false。先防删扫描无命中，0network/key/delete。
HB证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-catchup-heartbeat-20261014/r2/parent-review-bdfc0be630f64cbbbbfe80d4ac0c85ec，independent-17.*、counter-root-replayed.*、all-manifest-pins-audit.json。提审可应用 patch：ops/c2/gen/proposals/OBSERVER-HB-R2-e8c1fbf7-against-4fb7.patch，基线4fb7；不覆盖主库c485不同算法源，不把HB混入此次keyed运输授权，未部署。
[ESCALATE] 请一级审此 HB-only 补丁部署范围：每处理块可刷新 HB（10s节流）、坏时间保守 stale、HB写故障不记虚gap；独立测试已过。建议待 keyed 运输验收后单独合审，不阻 R7 原文/免费试跑准备。
试跑计划 DRPC-FREEKEY-TRIAL-PLAN-CN.md 已写30min真head检查/回4fb7/24h指标口径；R6收尾已满足，不等R7。真实试跑仍未启动，当前0新RPC/0生产启停/0签名广播；key值未读出或写日志。
