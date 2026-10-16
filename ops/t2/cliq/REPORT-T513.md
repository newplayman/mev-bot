[ESCALATE] T513 T508纠正了税假BOUND与事件交集，18原tests0；但将remote capture UTC与Mac receipt elapsed要求1ms相等，1950快照全拒。根读monitor.py:40/50/118与read-snapshot.py:6证为不同采样/机器时刻，原spec写错，非生产时钟故障、非执行器质量失败。补派同档纠偏，严格以远端UTC筛窗，receipt elapsed仅诊断，右界不放宽，最后几秒缺口LOWER_BOUND。

UTC 2026-10-16T15:45:12.007838+00:00。执行器gpt-6-luna/xhigh，档2，第spec clock-domain correction not quality failure次，实际PID58225。ROOT `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t513-sixhour-time-domain-20261016T154416Z/evidence-t513-20261016T154416Z`；controller `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t513-sixhour-time-domain-correction-20261016T154416Z`；spec `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T513-SIXHOUR-CAPTURE-VS-RECEIPT-CORRECTION-20261016T154416Z.md` SHAee35df4c2ae9a1890c74cf0df77159cc2883215385424f49d9f0f5c857897b40。20min/退出守护齐，退出不当通过。0生产签发/key/锁/写账/新feed/服务修改。

R4实核证/完整A审请求准备=`ops/c2/liq/t512-r4-final-intake-20261016T154200Z`。SOURCE c1f1c8a5/38、OUT9bc76f58/227、完整candidate44全同；native62241/bridge d856/R2原语不变。原48tests0、根两字段篡改tests0。

6h观察strict21600与前置≥70%POSTHOC不变；T508原timer52180及T50337363仅产各自原件，不改不重启影子/主监护。T51315:59:45新唯一路径计时语义纠偏，不把unknown或边界后累计当窗内数。批量草稿NOT_READY，回滚条款须用户拍板，bootstrap10/17 00Z到期。
