[ESCALATE] T475 T473终版411项已派同一非作者luna xhigh；终态证据范围冲突先报

UTC 2026-10-16T12:04:49.730025+00:00。实际执行器PID 62261，同非作者UUID01a14428-863f-78d0-ae17-d25a66eea116，gpt-6-luna/xhigh，新增授权候选首轮，20min+退出守护齐。

- spec `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T475-SMOKE-T473-SAME-NONAUTHOR-20261016T120420Z.md` SHAf2d2f00bf53956d99c1157fa67942647a5010c33f383246e5b6f4e9a1fb0be69；OUT `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t475-20261016T120420Z`；controller `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t475-smoke-T473-same-nonauthor-20261016T120420Z`。
- 候选 `ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z`，manifest355ad250/411，early9769d9e2/native5739d37b；createca5f/r2_sender98ab/rebuild8a1a不变。原报告RPC42合成signer边界PASS，未冒称根重跑。
- 三必查单列：final_cost=实签gas×maxFee；latestbasefee≤实签maxFee、所有帽不变；签名器在gate之后；新rid须与授权“无final-sign-gate.json”一致。
- 根初查冲突：native_wei:63要求过去的signer_constructed/key_read_state=false，:66/73要求存在final_sign_gate，:78校验该BLOCKED文件；新入口亦要求三证含此文件。实际旧live无该文件且key已读。已明确让同审者对照授权/事实，不造证、不补写过去gate、不用新代码模拟事实释放过去rid。该冲突待独审正式结论，当前不准追加。
- test_t464_live_rpc42_replay:66仍TemporaryDirectory，报告自述先失败日志被覆盖。审者不得直接运行自动删测试；仅可在审者新保留副本机械替换后披露diff复跑，或明确阻塞，不改作者冻结件。
- 同时请审者按main完整18键算法做0RPC草算，411/trust键齐；新gas绑定与独审未定前标NOT_FINAL。旧双角色资格不复用，独审原件提交后才交T1J新rid专项审。
- bootstrap10/17 00Z硬边界。当前0生产锁/0key/0写账/0签发。
