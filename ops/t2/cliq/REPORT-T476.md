[DONE] T476 POSTHOC N末态minProfit=1真实重放与只读工具组件验收

UTC 2026-10-16T12:07:40.137730+00:00。原件 `ops/c2/liq/t476-posthoc-r2-root-intake-20261016T120740Z`；源ROOT `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t473-posthoc-N-tighten-r2-20261016T115202Z/evidence-t473-20261016T115202Z`。

- 原62清单SHA0差；原14测试OK日志在，根抽跑缺hash/length0RPC与伪事件emitter两测试均exit0。代码已复用冻结bridge d8566d32的build/decode；缺字段拒、有界read(MAX+1)、独占输出、固定loopback socket闸落地，删除调用scan0。未做生产A审，不把只读工具称真钱资格。
- 原18+新9=27逻辑RPC、199341B；27组request/response/id全核同。新seq23/24/26/27的真实请求字解minProfit均1、from=owner、tag=N、to已部署合约，final/cd0 SHA分列。两getCode是14231B/adc63869。
- 两条eth_call均成功0x；模拟status=1、合约ArbExecutedN事件匹配：89990566四腿 amount6372425715466391/毛利44511882644931wei/gas684039；89991226两腿 amount5785646257353647/毛利17050417296710wei/gas378253。旧final模拟gas684087/378301单列不混。
- 未采该历史块完整费用/最终发送费用，不出净收益与$/天，n=2仅历史可执行性资料；不是70%门槛证据。tool只读取，0签名/发送/生产账本；本轮C2仅离线抽核，0新RPC。
- R3 T471同桥组件已收，待SMOKE最终native重基后整包A审；不因此启动sender或交用户批量授权。

T475预审更正（T1J12:06裁）：原文“无final-sign-gate.json”在native:79为须缺席，先前根初查称“要求存在旧gate”撤回，不列finding；真问题为:65旧现场signer/key写False，作者已获一级要求改True且signing_invoked=False。62261本轮审照常保留原件，作者新终值后resume同会话补审并以最终manifest重算18键，旧review不伪改。
