[ESCALATE] T049 S0-GRAPHQL-PROGRESS-FIX首轮medium67601自动清理测试版本待机械替换；实质候选保留，另有功能残余待R2核验，未复跑/合入/部署，接high第二质量轮。

23:30:43Z实际核退出。先扫三源/新runner/真实diff无直接命中；继续核执行闭包，evaluate_suites.py独立Popen运行旧test_s0_candidate_loop.py，原旧script有11处tempfile.TemporaryDirectory()且无持久替身，dependency-safety-gate实际命中，先停用该测试版本；依一级澄清只建不删机械替换后安全复跑，实质源码不据此否定。eval stderr23:27:56显示临时路径codex-t2/tmp/tmplo…；现缺unlink系统事件/逐file前后证据，真实删除数UNKNOWN，不能声称0删除。二级没有复跑这些脚本。原文件、日志/输出都保留。
报告错误也已核：candidate11项3FAIL（候选schema/offset/watchcache miss），与此前baseline test_s0_p0_progress.test8不是同失败，不能统称已证旧基线。7专题/10watch/10P0原exit0保留但不给全PASS/部署证书；runner直接script可能漏main后定义test（规范导入candidate12）。无manifest.json，仅报告三个SHA；根逐文件hash保parent source-manifest。
实现残余：failedgrant时guard_acquire_s未累加真实等待，写0误报；首增加type(exc).__name__裸匹配允许同名未知schema异常转transient，须撤且统一可信模块；4turn串行+publicnode.internal.test不等持续真实三方，阈值.995不能称>=1。15s父deadline→dispatch None传递是允许范围；不为测试全绿松offset/预算/未知失败硬闸。
high第二质量轮82782/守护82778已派，独立WT wt-gen-s0-graphql-progress-fix-r2-20261013@2794cdf2，DATA同任务/r2，00:20Z（10/14）；medium同任务一次实际失败可升档。原failed三源仅复制供修，生产仍原值；安全runner必须执行版本0禁用调用、透明持久测试copy/AST转换可读旧source但不得执行有清理旧脚本，显式DATA tempdir、所有产物新UUID/x，先rg后test。两质量轮后部分接受不第三。
G1应用流72254同时已退，首扫6交付script+diff无禁用调用，正在核43manifest/raw/资格范围；不能因先无匹配就宣安全/资格PASS。本轮未SSH/服务启停/S1 R5/资金，observer5596…提案仍未部署。下一T050。
证据DATA/s0-graphql-progress-fix-20261013/parent-review-83fbbee4c12745538178a49e15fb1e0f：actual-diff.patch、safety-gate.*、dependency-safety-gate.*、source-manifest.json；原eval_run_d09f0fd3原stderr/exit/summary及report/evaluate_suites.py保留。源SHAguard2b9ac37…/watch8f4e90…/test9e000073…。
