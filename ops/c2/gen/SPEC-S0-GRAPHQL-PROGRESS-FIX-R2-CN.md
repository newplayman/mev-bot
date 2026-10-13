unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
Do NOT use run_in_background / background shells / spawn agents. Run synchronously, write REPORT and finish.
第二质量agy high（首medium67601已实际quality/hardline失败一次），截止2026-10-14T00:20Z。独立WT wt-gen-s0-graphql-progress-fix-r2-20261013@2794cdf2；DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-graphql-progress-fix-20261013/r2；ART主线路径同旧spec，允许原位改WT三源，仅原SPEC-S0-GRAPHQL-PROGRESS-FIX-CN.md范围。禁止网络RPC/HTTP/WS/SSH/生产/签名/keys/S1冻结修改/安装/提交/删除/覆写证据；RSS<300MiB，每实验<=60s，产物每次新UUID/独占x，代码/指令正常原位小修不得删重建。
先自查所有交付脚本及将被执行的脚本闭包/diff禁用调用，命中停止不执行、保扫描stdout/exit。别只查新test不查runner引用的旧script。首evaluate_suites.py直接Popen执行旧test_s0_candidate_loop.py（11个TemporaryDirectory调用、无持久替身），原eval23:27:56路径/Volumes/.../codex-t2/tmp/tmplo…且11测3FAIL，该runner版本先停止执行；按一级澄清机械替换临时目录后可安全复跑，不据此否定实质代码。实际删除文件数缺事件证据UNKNOWN，不能反说0删除。根没有复跑被禁的脚本。
首medium改版source/test已从独立oldWT复制到本WT供窄修，原文件与stdout保留。首7新/10watch/10P0报告过，candidate11中3失败（候选schema、offset、watch cache miss）并非此前baseline test_s0_p0_progress.test8；不要把未知失败同义替换或放宽生产闸来全绿。规范模块导入后应candidate12项（直接脚本main可能漏后定义方法），所有导入失败fatal。
必须修：
1 修测试执行安全：可保存新的无清理persistent测试版本（或透明AST重写/转存旧TempDir calls到KeepPersistent，旧原文件仅只读输入不执行）。所有实际执行版本先rg为0禁用调用、manifest记录源SHA/转换/执行版本SHA；不得用有命中脚本+monkeypatch自称豁免。禁止隐藏清理alias、不要TemporaryDirectory cleanup；tempfile.tempdir先明确DATA防probe删除。实例uniqueDIR保留，不改/删旧source。每回归报告真实fail/skip；已有baseline不能假说3失败都旧已证。
2 原实现guard15传入acquire但内部dispatch默认5可缩短，首修timeout_s=None+deadline_mono保outer限额是允许范围；复测父/子deadline精确、有界及callback字段，STOP及时返回。403/429/600sban/2400/120/450不松。
3 diagnostics.guard_acquire_s现在只成功grant累加、真实15s GateTimeout时写0，应在failedgrant测到实际等待并记录；duration用monotonic计量，本地sleep实测非写计划值，物理attempt含HTTP失败时间戳保留；失败coverage/watchsizeUNKNOWN，不假page/totalcount0。
4 首额外改分类type(exc).__name__裸匹配("GateTimeout","HostBanned")会让同名未知schema错误当transient。撤裸名称判断，统一canonical module imports/实际可信异常类型；补假同名ValueError反例应fatal，不60s无限重试。不得放宽unknownfailclosed。
5 三方请求首7测仅串行4turn/使用publicnode.internal.test、阈值.995与“>=1”矛盾；改真实observerproposed+真实guard混合canonical aliases持续/实际commit及mockphysicaltimestamp，前台<=30s，不用<1容差冒严格1。若实际<1如微调度/旧observer不能保证就报UNKNOWN，不强设PASS；不伪安装/修改原observer及S1stage。新guard默认minhost1；未部署observer提案5596…只测试，不生产；冻结R5写入方没有被证明全机，仍UNKNOWN_NOT_ELIGIBLE。
6 除原三源和新的DATA安全runner/testversion不改其他源码/参数/candidate ledger默认None；禁止为测试绿修改offset/budget/route/资金逻辑。保存完整SHA/实际diff/单次stdout-exit/resource/逐页与锁分段数据，原DATA不覆盖。
交REPORT<=40行（先防删扫描再测试），No Commit/No Deploy。两质量轮后残余二级部分接受、不第三。禁用自动清理调用先机械替换再安全复跑，实质按原证保留；无需找用户批准只建不删的临时目录。
