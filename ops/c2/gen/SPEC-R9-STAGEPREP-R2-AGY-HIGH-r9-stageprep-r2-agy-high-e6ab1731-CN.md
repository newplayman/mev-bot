unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
一级11:10执行器纠偏，明确派你 agy gemini-3.8-flash-high；新OUT唯一产物，仅该OUT写入。只读源/交付，不改源/测试/branch/生产，不SSH/RPC/HTTP/key/sign/send，不spawn后台、不管理生产PID、不git提交。每case<=60秒/内存300MiB，前台脚本实际stdout/exit，先AST/rg防删。任何钱包keyfixture内容不得打印。最终未commit不可冒终验PASS，草稿发现写PRE_REVIEW；root后续提供finalSHA再执行最终验收，11:35交本轮结果。
R9 stageprep 第二质量轮，首medium builder只准directchild/2files/16pins，与真实R9三代码文件、旧16已有两个测试pin不符；失败一次升gemini-3.8-flash-high。只写本OUT新脚本+离线测试证据，不改源/生产/SSH/RPC/key/sign/send/git，不后台。截止12:10Z。
作者WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r9-fnCWSC，仍最终回归中，不得自行freeze实际源码；源码只读适配。旧模板=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-r9-paid-review-20261014T111327Z-5d808359/r9-stageprep-review/{local-source-bundle-draft-r3.py,remote-stage-builder-draft-r2.py,dryrun-audit-runner-draft-r16.py}。
任务：新版本bundle支持2fcfc956c9f7fcce87c1b364844bd6a7ff4f34dc祖先(不硬directparent)、最终SHA/HEAD/相关代码git diff clean与声明SHA核验，最终三个文件sender.py/test_sender.py/test_smoke_r7.py；允许本WT已有自有REPORT文档commit，报清未追踪不删。将三file打包并校验各SHA。
新remote-builder必须保留原R8全部16pins，更新sender/test_sender，新增test_smoke_r7，最终17pins；绝不可为维持16删除旧test_prelaunch或test_sender。运行时config、registry、artifact、proof、529守卫及其他14旧文件原SHA保持不变。新唯一stage目录，open x，不写R5work/budget/旧stage，输入finalcommit与三fileSHA、r8manifest固定7206e1309fb757b48ed9b6e4588ebaa7f6f7dc7ca9797d60dcfcb8a8c6135665。
审实际当前CLI --smoke --stop-before-sign dry-run和r16runner：必须调用真实sender.main->_submit_fast预飞+late健康所有阶段，阻断真实key加载/sign/send但不能以stub初账或人工PASS替代；链HTTP仅公共base.drpc.org(公用无key)计原R5300同profile、start>=142/结束>=164/sign82、最大63真实HTTP，物理spacing>=1.05，不修改guard规则、不写work/STOP/fee/round/dedup。hook签前时间闸之后停止，本轮dryrun无用户真钱批准。
若r16不能兼容最终CLI trace结构，出适配新版本，源guard不改、不用再次fake额外PASS。offline自检预加载stdlibfile-b绕audit只针对真实库schema不能掩钱包读取；真实stage采用已有生产venv，不缺eth_account/rlp，不Forge不重编artifact。root负责实际SSH/stage/dryrun，你只准备脚本与真正正/反离线运行，0RPC。
每脚本先AST防删、实际输出+exit+动态变量总结。先跑3file多commits打包/旧16->新17/预算与work字节不变/mismatch拒写/oldstage immutable等反例；保留旧失败输出。不得把'脚本写完'称实际stage/dryrun通过。

OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-stageprep-r2-agy-high-e6ab1731
