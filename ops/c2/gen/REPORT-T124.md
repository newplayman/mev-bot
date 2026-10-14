[ESCALATE] T124 常设S1 fresh资金闸初版在途核：尚未冻结/未验PASS，纠正四个边界。

时间2026-10-14T21:04:45.628091+00:00，任务 /root/s1_live_observer_fresh_gate，codex gpt-6-luna high；实际独立WT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-live-observer-fresh-code-jadyhgif/worktree，baseb0/5f89。一执行器不占RH，无生产连线。
- 首初版仅新增observer_fresh_gate/sender调用与新测试；HB读显式path、大小界、strict fresh、独立头3块/header/read6s/HB30s。早期缺gaps_count默认0、允许HB cursor字符串已要求改strict int/未知拒。
- 首初版把历史UNBACKFILLED全部要求BACKFILLED，超出“未记账缺口禁止”语义；已要求按真实ledger范围/状态/数量/时间/SHA证明已记账并保未回填，不新增输入ledger_recorded=true假字段；返回值可派生该证明。
- 首最终边界按固定GPO块header证明最新头、其后资产请求无末次head重核不足；作者提出加1次最终latest读取并旧head严格相等，这会重演R6。已要求按≤3块/6s/canonical及费用安全界证明推进1/3块，推进4/重组/费界未知拒，不借“相等”称已解决。
- 新最终latest预计未来每候选+1 RPC，仍纯离线实现；额外canonical/GPO刷新若必需须列成本/未知，未来新机dry与费用/RPC预算复核后才实际调用，当前R5209/300未动。
- fresh先于载key改变了cache采样主体：原account.address→public hot_wallet_address；已要求载key后intent前身份完全一致拒、缺配置拒、补纯合成反例，防错用另地址nonce/余额。原opening余额采样因account=None跳过，要求抽方法补原日账snapshot，不靠异步prefetch碰运气。
- smoke/nonS1明确保持既有边界；readonly必须经过同一fresh/健康块≤3的末闸并在key/sign/intent前返回，不把未走过路径当PASS。
- 作者按实际AST排除Anvil14后选safe94+pre22，前台首回归出现4errors尚待原trace；数量不沿旧16猜，要求同b0源基准复证且不得随意缩测试。新正fresh为合成，实际录制U26D是负例，不能称新机鲜源/全dry PASS。
- 此为首轮冻结前小核/反馈，不是第三轮输入诊断或B0同spec；工作树仍在作者手里，不合入/不启用；独立审/golden/新机真实dry/一级终审之后才判断版本。
已完成输入两轮PARTIAL与ROOT真构造小核见T123/f821fdb0；P7/manual/生产bootstrap/241分母仍另外残余，不因fresh初版开始而算全四验。新机observer保持停、U26D/S0/S1未操作；0RPC/key/sign/send。
