首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不签名不发送不部署不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：agy2 gemini-3.8-flash effort high；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。

# T327 T323离线绑定器非作者独审
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-posthoc-v3-independent-20261016T014008Z/evidence-20261016T014008Z
AMD_ROOT=/data2/liq-posthoc-v3-independent-20261016T014008Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/four-would-posthoc-20261016T014008Z/T327 (dispatch.json含真实模型PID)

非作者独审首轮，0 RPC/0 SSH/0联网(模型本身调用除外)，只本地读 frozen source与raw。作者第二档codex gpt-6-luna xhigh PID55737已exit。候选 WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-posthoc-binding-luna-20261016T011309Z，scripts/liq_posthoc_binding_v3.py、tests/test_liq_posthoc_binding_v3.py；交付 OUT=evidence-20261016T011309Z/OUT-T323-LUNA-20261016T011309Z，MANIFEST-v2.json SHA7189fa023ca64ff1eaecc310edaa2a5dc0514cdb493f0b1e12b156e2ba976916，187entries。检查当前精确SHA源/输出，旧.exit全2可能capture脚本rc记录bug，不能采其rc；root真正复跑15tests=0，原件 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t326-precheck-20261016T014000Z。审其源码capture是否真实rc不保存而固定2，单列原command证据不能证明成功，但重新前台测试可验证数字。
根反例原件在主树 ops/c2/liq/t321-newheads-intake-20261016T0100Z/T320-ROOT-COUNTEREXAMPLES.json，请读取本次真实路径，作者没找到不等于不存在。独立运行五类变异+自然正确/错误raw(有正确样本再纳正)，测试工具网络阻断。查“本地quote”是否独立固定输入与真实状态同一、manifest是否caller可随意换且allowlist变异是否生产可控、params N−1/header/blockOverrides/prefix/canonical/system语义、executor event严格解码。不得以重写manifest把tamper重新洗成trusted，不用eventprofit抄local。0样本本身是合法负结果，不因无样本拒收严格工具；但仍须列无法供真4would的准确输入缺项。
注意T31315同输入真实数据一级已收，只是T323自己bundle未带其30raw refs；不可据此推翻T313数字。旧shadow快照10222/0would不是新T32429329/4would，不混淆。审报告数字与REPLAY-RESULTS-final1、actualraw逐项对账。允许复制待测源码到你新ROOT但禁止改作者候选，发现问题报告而非越权续作者，≤20min交独审结论+原测试/stdout/rc+源SHA+≥3raw抽核。
