首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不签名不发送不部署不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：agy2 gemini-3.8-flash effort high；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。

# T328 T322真实池执行器税证据非作者独审
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-pool-context-tax-independent-20261016T014008Z/evidence-20261016T014008Z
AMD_ROOT=/data2/liq-pool-context-tax-independent-20261016T014008Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/four-would-posthoc-20261016T014008Z/T328 (dispatch.json含真实模型PID)

独审首轮，0新RPC，不开HTTP/WS、不写生产registry。只本地cachedraw；若需远端材料仅ssh d3-111-claude只读copy，不额外链读。作者agy2 high51308已exit。
输入ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-pool-context-tax-20261016T010626Z/evidence-20261016T010626Z；AMD /data2/liq-pool-context-tax-20261016T010626Z。MANIFEST.json14源文件，实际另manifest自己外共15。code pool_context_tax_sim.py SHAfb9189c0…，REPORT ffff37e983bc14ebd531451f3813b1df097c9beb50386abf60204ae8bf03b516，RPC ledger a13430114ac1ef4f004af985bcda1e3344d374d20e78769ac512c43b4a46dcec。需核全SHA/原测试(只跑mock且socket封网)/962RPC原reqresp(id/SHA/块号/context)及≥3独立raw样本，特别shadow8context全部核。
不得照抄82context78zero/4unknown、16sample12pass。必须看真实模拟call所有5status、sender/recipient前后balance独立差、amount来自同腿trace/小中大distinct、transfer from真实pool或executor/真实extcodesize环境，任何缺status/零转账/同地址/call中途revert不得零税。只balance mapping overrides，slot有两探针原证，无flag/exemption/impl/code替换。
重点潜在缺口而非预设结论：baseline样本N−1=88338270在真实executor部署之前；CODEHASH_REGISTRY记录latest不能证明simulate历史时executor有码。必须查原request是否保留真实executor code/上下文、pool/token impl/code历史块一致；若仅用0code合约from，contract-specific tax结论UNPROVEN。如代码override只注入真实frozen executor但原spec不准，列范围差，不事后扩大scope。同样首调是否观察实际生产transfer调用者，fromcontract且validation=false支持程度须真实raw实证，不凭mock。
输出逐sample/scoped16表，哪些方向/金额/块能证及哪些仍UNK；最早4would blocks89679511/518/519/522所需真实context是否覆盖另列。小历史点不能生产永久zero tax；任何“12放行”不得采信为live授权。报告主要gate缺口一次汇总，最多两轮纪律；本次只审不改作者/不补RPC。
