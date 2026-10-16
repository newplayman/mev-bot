[ESCALATE] T546 授权R5仅第4条与新nonce规则同步，交T1J审，NOT_READY。

R4的“latest=pending=原生next”随17:08发现一起废止，改原生SHA固定锚+扩展闭环next_nonce；回滚真实消耗nonce可前移，未发/UNKNOWN/未闭环不冒计，外部交易/跳号/原生SHA改即拒。本轮不需/不追加daily_proof，冻结原语仍不改；其余日5e14/单1e14/累计2e15/floor4e14/20arb0probe/熔断/截止10-18T00Z原样。

文件ops/c2/liq/t546-batch-auth-r5-extension-nonce-20261016T171033Z/USER-AUTH-DRAFT-R5.txt
SHA256 6b40286ae752544c84a8082303518d5971c6ba2721092fa900cf1cf9164aca6d
DIFF-R4-R5.patch仅第4条，待最终源和全部前置齐填FINAL-BINDINGS再终审，不提前交用户执行。
