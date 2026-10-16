首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不做真实签名/发送/部署（既有离线测试仅可用合成测试key）不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：codex exec gpt-6-luna effort xhigh；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。



# T393：T361新候选第一轮非作者 gas 独审（新会话）
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t393-smoke-independent-r2-20261016T071147Z/evidence-20261016T071147Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t393-smoke-independent-r2-20261016T071147Z
CANDIDATE=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-t361-negative-ni-20261016T060000Z
T281_BASELINE=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-t281-zero-l1-20261016T043346Z
PREVIOUS_REVIEW_ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t281-gas-independent-luna-20261016T045308Z/evidence-20261016T045308Z

用户本轮明确要求立即派新codex exec gpt-6-luna xhigh非作者独审，新候选第2轮；之前T361发现代码反例不算执行器失败，不升sonnet，不假改旧REJECT。作者t2-liq已知uuid 01a13b70-334d-7e31-b459-41195823c178（可能会话轮换，以原始dispatch/交付溯源并列），不得复用作者/旧reviewer身份。本次新模型会话从原始启动输出提取uuid；不可得用明确derived标识+dispatch SHA，不编造模型UUID。PID等dispatch.json启动写好后从文件取真实模型pid，不用子测试pid；允许完成后PID退出。禁止转派，不访问其它会话秘密/历史凭据，只审公开产物。

先实核以下冻结字节：
- early_smoke.py SHA 19a1deffaf370478bc1a0bafcf014ad6bd5faee75c7cb7825c9e569a0416b653
- tests/test_early_smoke.py 277b43eed874e5bb101f7468b60930b01873b34a1e57c97ea9729236cb91bb52
- SOURCE-MANIFEST-T045-FINAL.json 4c2b5755f91c65a12a50b6e1992ee7fa7d530e7833d05534a22923f85f6d5dde，85项均重算；gas review request642e8e29e25988aac24555496e14688c30d18c04226cccec604bdfb8e7d9f0c7。
- native_wei ec0864d7da9932dd7d02539259daafbc45b7ac4acac647e133732894021fb0b2
- native_ledger_rebuild 8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8
- r2_sender98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262
- create_entrypoint ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b
- runtime adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4
这些未变必须对原文件字节，不能仅信报告/旧manifest。候选作者报告 ops/t2/liq/REPORT-T361.md；实际全部代码diff相对T281基线逐文件/逐hunk核，预期仅early_smoke新增any(ni[k]<0…)一行与test新增两行，其他manifest/request更新可解释。若scope外变更一并报，不自修候选。

范围：
1. 全diff相对T281（包含tests/配置/manifest变化）。读取原T281-NARROW-DIFF全文与旧T361原审结论，不需重新寻找无关扩展功能；旧原件作只读背景，不据原ACCEPT假推新候选ACCEPT。重点 :319–324 三字段类型先核(type is int拒bool)、三字段统一非负，正L1 estimate=-1真实调用必须SmokeBlocked；负base_fee、负l1_gas同拒，零L1只chain4663/ABIverified/[0,positive NIbasefee,0]/positiveheader，0gas+positiveestimate仍拒。
2. GAS-REVIEW-REQUEST-T281.json required_review六项每项file:line+原证SHA逐条结论：T266/T269原请求响应至少3条SHA/id/params/结果；ABI selector0x77d488a2/96B/uint64,uint256,uint256；header定价不取NIbasefee、positiveL1原等式不变；eth_simulate intrinsic不重复算、动态calldata逐run intrinsic。费用帽gas120000/limit156000/smoke3e13/create3e14/day1e15/envelope2e15/floor4e14、签前min(prepared,3latest)、nonce/余额/canonical/STOP/源pin/签名边界/18键/readonly不读key不回归，F3重建48硬拒不改。
3. 真实测试全部在ROOT新唯一candidate副本，不写冻结候选/旧test-artifacts。不要运行freeze_manifest.py，会覆盖原件；验证85pin即可。扫描待跑测试与程序禁删/自动清理/宽ps/外连/签名正文泄漏，必要仅新副本机械keep/mkdtemp修改并留patch/前后SHA，不能改实质行为。PYTHONDONTWRITEBYTECODE=1，TMPDIR/CARGO都外置盘，Mac单进程<300MB；本单Python112小测试可Mac隔离运行，不需要SSH/联网/实盘机。默认socket阻网包含子进程，允许已有loopback mock桩如确有必要须说明且禁止非本机连接；无真实RPC/0key/0生产锁/0签发。
4. 必须重跑：
 a) PYTHONPATH=.:tests python3 -m unittest discover -s tests (原112,按实际n报告)
 b) PYTHONPATH=.:tests python3 -m unittest test_early_smoke.T281ZeroL1AndIntrinsicTests -v (原7)
 c) 旧T361所有11负例原测试 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t281-gas-independent-luna-20261016T045308Z/evidence-20261016T045308Z/review-run-20261016T0453Z/candidate-extra3/tests/test_t361_review_negative.py，先核该原件与旧审命令，复制到新副本测试不修改断言；独立单跑11项(也可新完整套件123，但仍分别报告112/7/11真实数量与rc)。不能只重跑作者新增1例。旧原extra与extra2如有差必须查旧最终命令使用哪版，真实11负例全覆盖，不借不存在路径。
 d) root看至少一条修前失败→修后拒绝的同调用断言，原签前/正向零L1和positiveL1正向仍过。
每条命令真实stdout/stderr/returncode记录，别用测试脚本自身exit0掩盖断言失败；不硬编码通过数。
5. 输出新不可变 raw-review.json/review.json/REPORT.md<=60行/GAS-BOUND-REVIEW.json/diff-full.txt/pins/commands原件/manifest+SHA/实际executor-output。gas审按候选GasPlan._verify_review要求schema与static bindings生成真实verdict，先看代码不能MOCK_ACCEPT。review author_uuid/reviewer_uuid/executor_pid/dispatch/output溯源齐；当前只闸1，不提前产18键资格ACCEPT。全过后主代理提交ART再最终gas/asset/deploy/cross材料定稿→18键independent绑定审→一级level1→实盘readonly/stat；本任务不越后续闸。

本单只审，不改真钱代码、不向t2发指令。即使发现问题全列一次，资金准入仍由五闸，不能以worker一个ACCEPT代表发送授权。20min检查+退出守护，交付后自然退出。

## 本轮纠偏：只审闸1，不设未来闸循环依赖
首轮T380原件 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t380-smoke-independent-20261016T062851Z/evidence-20261016T062851Z/，原REJECT保留。根核它漏复制公开AUTH导致112 errors7；7gas/11负例已rc0。它还违背禁转派另启codex PID49570，不沿用该review身份。本单你即唯一high审查者，绝对禁止codex exec/agents/collaboration等再次转派；直接审/直接跑tests，review PID必须本controller/dispatch.json真实模型PID，UUID从本会话启动输出可用则读，否则derived并明示。
1. AUTH是公开信封文本，不是key或credential！必须从冻结候选根复制 RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md 到新candidate同名位置，核字节SHA与native_wei.R2_SHA一致；这是离线测试数据，不授权资金。先验所有112依赖齐。候选原author报告绝对路径 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/REPORT-T361.md 存在，不能把candidate/ops/t2/liq不存在判作者未交。
2. 当前任务仅GasPlan逻辑六项独审。gas review request仍PENDING、gas-plan.template审查SHA为null是本轮尚未审完的正常状态；18键材料/两角色/余额真实观察均是后续闸，本轮只确认相关源代码保护未回归，不作为gas独审ACCEPT的先决条件。不把本次ACCEPT当发送资格或资金授权；若源码真缺保护应报告真实finding。
3. 原T380 5对raw请求/响应字节SHA及ID实一致，3个params散列不一致是原来源报告的公开地址脱敏或JSON序列化算法所致须实际对比来源：候选无真实key，EOA/to/calldata公共链数据不应以“钱包秘密”隐藏审计。请核真正请求JSON参数，不混整体SHA与脱敏params摘要。若原摘要确错，列数据元信息缺陷与数学gas逻辑是否受影响，不能造请求或改原件。
4. 原REJECT所含“没有余额实查”正确但仅限读到真实预飞前UNKNOWN；本轮0RPC不读取钱包余额，不为这项另联网。
5. 必须实际全套112/7/旧11逐条原输出+exit，修改只可新副本机械临时目录保留/禁删替换，资金逻辑不改。禁止新写signed tx原文。任何源码真实问题仍如实REJECT，不能为收口硬ACCEPT。
6. 不用统计DEGENERATE把确定性单个负例排除；一条反例足以推翻不变量。n=112测试计数可如实报告但不是收益统计人口。
身份/溯源/源码85pin+九显式pin/6项fileline/命令原件仍全覆盖，20min检查。只读离线独审、0key/0RPC/0签发。
