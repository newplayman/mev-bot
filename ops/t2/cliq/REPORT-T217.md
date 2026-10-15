[ESCALATE] T217 生产套利 sender spec + R2逐条对照已备
- 路径 ops/c2/liq/rh-production-arb-sender-spec-20261015T164412Z；REQUEST.json含完整SHA，SPEC 2dd03c4c10be，MATRIX d198c88f8c36。
- 选择第二写码通道：由一级审→用户本人t2贴只写码离线测试原文；本线未向t2下令/未派新luna。
- 慢线slack≥2/最多9条/≤300业务行，R2原文11–35逐行映射；新鲜度不因慢线放松。
- 已发现接口冲突：同SHA R8 native_wei.evaluate拒arb，reserve parser也拒arb；不伪装create/smoke或绕账。建议一级裁最窄两点arb支持例外+新SHA独审；未裁只保持NOT_READY，不自行改原依赖。
- 记录最终calldata与模拟一致、gas/minProfit循环绑定和逐资产收尾；四验真实golden必须来自EXEC实盘影子，CREATE15raw不替代。
- 本轮0新RPC/key/锁/签发。SMOKE独审唯一重试仍排16:50:10Z；EXEC R3验收/只读起跑接续，不等待sender写码。
