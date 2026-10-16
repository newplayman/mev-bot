首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不签名不发送不部署不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：codex exec gpt-6-luna effort xhigh；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。


# T362 Universe metadata independent audit narrowed final review
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-independent-luna-20261016T045436Z/evidence-20261016T045436Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/universe-independent-luna-20261016T045436Z
CANDIDATE=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-quality-r2-20261016T035544Z/evidence-20261016T035544Z
同任务阶梯v3：T359 agy首次仅计划零产物；T360 agy第二次有产物但证据不合格，按用户令升第二档codex gpt-6-luna xhigh第1次。质量独审第2轮末次，本单若不达标先报一级裁，不自起第三质量审。作者73255，独审7748的以下原件仅反例供看，不能当审查结果。
T360=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-independent-retry-20261016T043415Z/evidence-20261016T043415Z
根发现：verify_universe_independent.py:83-88六项远程actualSHA直接赋expected字符串；:320-366 k1_audit全人口/3案例硬编码，未读取源exec_events；:401collector_safety ACCEPT常量；build_review_and_manifest.py:64-94所谓commands stdout/stderr/rc全字面量，非subprocess记录。根实核11交付SHA同、独立3batch20/50/90原reqresp SHA/id同、5pool raw字段同，故数据可保留，不能认可全套独审/coverage/collector复用。对照常量500pips文字也错(实际fixture100pips,tick1)。不要复制此造证形式，发现负结果直接报。
只做3项最小闭环，不重写collector/引擎/采集器，不新chainRPC/HTTP/feed/WS；可ssh d3-111-claude读取原/data2文件并在/data2本单新目录离线计算；不碰live/Ohio。Mac现成依赖不安装下载。
1) 冻候选universe SHA8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e +manifest14deliverableSHA。manifest.inputs8文件逐项真正算actualSHA：6项AMD文件通过SSH调用hash脚本，必须保留真实stdout/stderr/returncode/命令及调用原文，每项expected从候选manifest取，actual必须从字节算(新stdout不抄作者/根数字)。source exec_events/competition_rows/route_exec_rows来源细节从manifest拿，确保actual文件不是作者统计JSON。R5和staticV2fee本地真读，报告203只是文件人口不等同全七日K1。
2) 实际逐行读203 exec_events及相关有legs原源记录，用池种类+address+V4poolid正确key与supported注册表join，完整事件必须所有legs可支持，部分/缺失分开；不要只txhash存在当覆盖。所有日期/coverage计数均循环/分组算；每笔给tx/day/legs/support/excludedreason与source行SHA，至少complete/partial/missing3原case。变异负例在新隔离数据删除一个被用池，coverage必须下降；输入SHA改一字节应出现diff，禁止照常ACCEPT。若无法证明原schema，则UNKNOWN具体现缺，不能倒填79/114/10。可写新独立脚本在AMD计算再复制publicresult，新文件只追加/独占创建不覆盖。
3) 至少3reqresp独立SHA/id/参数与5pool原字段重解码(含fixture/V3非fixture/V2fee0/V2fee25)，V2factory原getter与静态fee表bind/证据层级，V4全部仍排除(121Initialize缺/368hook/45key)，V3metadata不代表engine/税兼容，所有production_eligible false；R2supported_pools/excluded_pools与旧pools/excluded顶层不兼容且未loader联调。evidence_ref需原字段准确映射不只substring。现有collector安全已发现duplicateid/gap，保持BLOCKED_NO_REUSE，不再为它做无关mock；只审registry数据可用性，生产不放行。
输出真实commands每次subprocess结果原件stdout/stderr/rc(不要手写stdout模板)；全输入/源/输出SHA；非作者review.json含actualPID从dispatch读、author73255、派单/输出溯源/审查结论按本次判据推导；REPORT<=60行；源数据变则结果可翻转。需COMPLETE覆盖与不支持数量但不把先前作者数字当门槛。20min检查，真正执行不只出计划。
v3保持STOP，v3.1一级作者负责，不给他发指令、不重复写码、不碰LOW37。
