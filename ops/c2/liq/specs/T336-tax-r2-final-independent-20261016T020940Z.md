首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不签名不发送不部署不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：agy2 gemini-3.8-flash effort high；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。

# T336 T332税研究R2最终非作者high
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-tax-r2-final-review-20261016T020940Z/evidence-20261016T020940Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/tax-r2-final-review-20261016T020940Z

这是T322/T332研究测税业务第二轮非作者独审(第一轮T328)，最后一轮，不得发起第三轮。默认agy2 gemini-3.8-flash high，仅0新RPC/0SSH/0网络本地cache复核，不执行任何采集器/network/build_review生成器，不覆写作者源或产物。本题只要组件证据准确、范围诚实可以部分接收；完整pool.swap未证是依赖项，不强迫改造成生产税工具或反复派同题。
输入作者agy2 high PID84006已退出，候选ROOT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-tax-code-context-r2-20261016T015538Z/evidence-20261016T015538Z。review.json SHA0299f1faae601b0f5be8933bfeee8fa189c450e181467406a6b5790c6ca7e2c0，files_sha256列9pin(源+data)，report自己未pin，不谎报完整manifest。真实code registry f75b53de…/ledger5846a5fc…/matrix8b136ebb…/tax_evaluator16739f21…/sim86fb6074…。原作者review写Executor&Auditor实为自检，不当非作者。
根只读初核 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t335-tax-r2-intake-20261016T020831Z/ROOT-T332-INTAKE.json：9pin全同、223reqrespSHA/id全同、96 simulate五status全1、96借贷=amount、matrix同96raw；同N−1四个状态89679510/517/518/521 eth_getCode执行器14231B SHAadc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4已证，旧历史0code缺口在此新scope闭合。
你要独立抽>=3 raw(必须包括simulate与一code，不只health/getter)，从原transfer calldata反解token/sender/recipient/amount、前后balance/status/returnData、reqparams parent块号、code/impl同块证据；核stateOverrides只balance mapping是否slot两探针原证能重定位/新复核，不改taxflags/code。所有96直接从raw重算并与matrix比；代码/TOKEN_TRANSFER_CONTEXT_ONLY才是可接受范围，不可依作者ZERO或case文字判断。
原18测试直接import同tax_evaluator，根封网重跑18=0，可只重跑其中关键或18很短，实际stdout/stderr/returncode新路径保留；再测生产RPC解析调用路径的自然反例，不仅纯helper测试。源码optional expected_block/actual_block/code_length有检查，但实际simulate_transfer_context调用只传expected_id/actual_id，从未把这三参穿入；query_native_balance错误回0可能伪装余额不足；id missing也optional路径需验证是否假绿。不要为了通过改作者代码，出风险/组件准入条件；现raw完整可以只冻结数据、不把采集器接受成可重跑生产工具。
另核金额scope：四块使用同tier2 WETH17005012252089493、USDG41514000，只有第一候选WETH精确；首真实V3out41513352差648，其他候选WETH20000000000000000/19638178337703401、V3out约48824692/48824626/47944511。按实际值算误差和所测区间，不说“各would逐笔exact_amount全覆盖”；税可依amount/tx.origin变化，三点无税不能推连续区间恒零。
T326已证4would真实call全回滚，一级T334明确旧A/B/C所有would都作废。故SCOPE_AND_DEFICIT对“依赖T326将来PASS”的旧表述应在你新报告指向影子v2修正后成功完整call，不能拿已失败旧T326联判过生产税。现目标结论允许：真实合同代码与所测点转账数据组件收；生产tax_gate仍BLOCKED。不能因为未覆盖长尾而把两token已证明的数丢掉，也不能因为两token无税称全宇宙税完成。
扫描源码禁止删除/覆盖重建(调用或潜在重跑'w'全列)，不执行会覆盖文件的build_review/suite。原件全量新manifest你生成在新ROOT；review真实pid从controller dispatch.json，不把测试子进程当模型、不要求活PID作审计准入。≤20min交实际非作者报告(≤60行)、数字/反例原件、完整输入源SHA、明示最后第二轮，若不达标本线报一级不第三轮。
