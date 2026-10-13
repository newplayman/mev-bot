[DONE] 首S0 watch诊修已验并拒收，两个独立反例FAIL；升high第二质量轮，未合入/部署。

实际UTC 2026-10-13T21:40:20Z。medium81129已退，WT519d8938，s0_candidate_loop SHA3b9141b3…/watch78523f2a…/test5655331e…三个manifest逐SHA匹配。二级相关回归74 tests/1.184s/0fail/error/skip、RSS91.42MiB通过；原报告称全量46与原raw59不一致，实际数以stdout为准。原已有watch退出silent边界/异常stderr/可见失败HB与cache失败留证方向可接受，但不能据此部署。

真实入口反例A：watchlist_precompute_loop的API抛ValueError未知schema，被except Exception归api_error，daemon下两轮fetch、wait60+60，只有fake STOP才停；未知错误不failclosed且无限重试，违反新scope要求。可识别暂态/API429与600s既有ban边界也未证明，不由单轮test rc3称下一轮存活。
反例B：统一pipeline watch模拟已派发rpc.seq+=9后RuntimeError，异常HB却rpc_requests_count=0/watchlist_size0/coverage0；未知或已知非0不能清0。故障HB要保留最后有证数另列last_known，本轮不明量UNKNOWN，原physical ledger不重置。
原invertedcounter候选末HB仍watch_worker_alive=true/exitCode=null，不能用它宣false实证；测试需同步后续真实poll确认死亡。failed.<int(time)>文件名同秒可能覆盖证据，要求唯一名。未知API/daemon branch/STOP/实际429transport与600s0dispatch/真实block完整相关回归一并补齐。

第二质量轮agy high97766/原生guard97762，22Z，首medium质量失败一次允许升档。仅原s0_candidate_loop/watchlist/必要test，保120/450/2400/1rps/600s、不动hostguard/S1/生产，不第三轮。合入部署仍须第二验收，原一级S0预授权不能代替源码验收；本轮未SSH/改运行进程。

原证DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-watch-worker-exit-20261013：REPORT.md/diff.patch/manifest/regression-p0-watch.stdout/exit；parent-review/{manifest-audit.json,regression-audit.json,regression.stdout/exit,counter_runtime.py,counter-runtime.json/stdout/exit}。原用Path.unlink的test调用被二级转存保留，0删除；fake派发不是实际外网请求。
