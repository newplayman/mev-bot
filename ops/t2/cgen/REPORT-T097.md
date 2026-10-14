[ESCALATE] T097：R9候选已冻结待真stage验收；paid observer已部署监视；两agy交付部分验收。

- 实际UTC：2026-10-14T12:06:19.785739+00:00。R9最高优先，目标12:20Z；AGY在跑2任务（final review high26911、stageprep R2 high37989），codex R9作者已交389b6777，未真实key/签/发。
- R9 commit389b6777c600332431aaf423c16012d22aa92255，sender6481e0d521f2deae86613375e8d03dc98e9960ede8b49b57e7295c1f642777bc；test_sender8a8d6e6b、test_smoke_r7 0d8d44d6。相关3源clean，自有REPORT-T002/T003未追踪，不删除。
- 原始全套179/179，180.013s，stdout SHA adb998b5ef21147e1de385de98f06b3e5b2954dd7e3ff6cbf9065601aaf788bb；源/输出独立核。4相位×2矩阵逐trace核验仍待最后报告。final-ready JSON已交两agy。
- 旧FIFO10:42冲突消息误导t2，12:04Z tmux纠正：11:08Z A/A已覆盖，现validator6行复用既有exact白名单；不再改code。启动142/签时82/dry后164/R5300原口径。
- final agy预审9实测0失败，但未FINAL_READY/错把作者库guard3f60当冻结stage529造成drift1，其报告固定audit 0不是独立运行证据；最终须新路径输出，不照文字PASS。stageprep medium旧builder directchild/2file/16pin限制拒用，R2 high准备保全部16+新增R7测试→17pin。
- 新机冻结stage+真实只读CLI dry-run尚未执行；预算原73/300余227不冒称新核，dry-run全PASS且余>=164前不出原文。
- paid部署源afa07f31/core25fb7b4b/transportc01db822；d16/fc57离线45测过。第一apply重复tools/__init__.py失败，现场0head/0新PID/cursor52591392/gaps5未变；保原目录。
- root两行小修（包init路径+新runID），实跑stage_bundle/fs SHA全部正确、防删AST0；controller894b8119。新目录preflight0RPC保护S03696337/908277。
- 12:00:35Z apply成功：4160360已退→55624，monitor55625；head52594944/target52594924；gap C [52591392,52594924)3532块，旧gaps5→6，保原CUledger514行SHA e605f2b9。
- 12:01Z HB age<30/cursor52594933真实推进；10min条件尚待600s原始样本，不先称PASS。付费仅observer eth_call，预算日1.9M/.57/月17本月10/余额<=2禁，50/80alert/00:05secondbook。
- paid live只读状态seq572/dayCU11440/day$.000348/balance9.999652；Mac主sync40129已绑定55624/primary_source原副本保留。U26D599177单独SSH核活，未动。
- health_tick添加9行只读CU状态helper，语法exit0，disabled_reason字串none不误报WARN；不新RPC，不读key。实际远程helper读取seq572已核，正式tick全脚本未复跑（避免额外head）。
- G1 API agy medium4774真实exit0：7/60 HTTP，rawSHA全match，min gap1.722224s/4290；462条波内去重、Top20排序/receipt块/txIndex/logIndex20/20核对。
- Top20偿还1157848.134610 USDC（$1平价是假设）；赢家bonus估值不当实得现金，我方净利UNKNOWN。历史因果quote0/20；资格UNKNOWN，部分接受，不当G1②PASS。ROOT-ACCEPT.json。
- backup readonly medium14065网络retry后exit0，49行/8syntheticcases。root真实反例latest nonce1/pending2仍HEALTHY_EARLY_EXIT；hash用SHA256非Keccak、健康RPC假result，不可运行。仅部分接受草稿，money98行+6测已有PARTIAL，receipt/ledger/适配闭环待补。
- 两新完成通知已验收，未当通知文字DONE即PASS；下一步R9独立终验→new stage离线0RPC→真全path→原文ESCALATE新一级，paid600s判据验收，不碰S0/S1/U26D。
证据：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-drpc-10usd-20261014T1057Z/deploy-r2/root-init-fix-73886b60/；/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-gates-next-20261014T113216Z-d9a352/；/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-final-independent-agy-high-8911dfab/；/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-stageprep-r2-agy-high-e6ab1731/。
