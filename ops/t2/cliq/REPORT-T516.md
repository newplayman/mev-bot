[ESCALATE] T516 真账本与最终R4不兼容已根复现，生产仍NOT_READY

UTC 2026-10-16T15:54:53.775591+00:00。ROOT-R4-REAL-LEDGER-REPRO.json实际本地调用R4 verify_native_ledger，SOURCEc1f1c8a5，真11行b1a09072不改；settle seq2/10缺net_loss，在R4:633抛NATIVE_LEDGER_SETTLEMENT_FLAGS_INVALID。此为最终R4同现，不能只说旧R3的问题。根0网络/签发/锁/账本写；不手补net_loss或放宽闸，转一级裁。

T510交件组件：旧T464 input e863重建原proof7d36/文件dc3f、nonce319，frozen8a不变；永久seq5/8证据离线路径映射后原native _load状态next_nonce320/unknownfalse、累计70810646466000。原生产账本last_proof_day10/15、covered318；R3自设当日+covered==next nonce闸会拒，T510以状态夹具逐项测试的date变更只是反例，不是生产实值。新nonce320 canonical input/proof尚未生成，0新增RPC，33既有材料只读取回；不能将旧proof改字段假新proof。

前驱ab33 vs60ad的必断链结论目前只是指定旧input链对不上，不证明所有合法冻结输入都无法衔接；生产追加daily_proof不是本线授权范围，尚无动作/不倡导直接写。T515 luna xhigh实际续只读兼容性调查+可执行脚本/原件+最窄提案，钱码与生产ledger均不改。

T512非作者仅计划/ROOT0，原件保全；T514唯一同档retry已起。不拿其计划或自称前期调研当review。完整A审在最终稳定且能读真账本的包上一次做，草稿继续NOT_READY。

当前T511 POSTHOC/T513时间域修正并行，本轮新派T514/T515后≤4模型；6h严格截止15:59:07.235804Z不变。bootstrap10/17 00Z到期。
