[DONE] SOURCE-DISPATCH 第一轮部分验收；316b4a31接线已证，最终runner同SHA测试与整体两腿就绪暂不接受。

- 实际提交 `316b4a312f62c26325bcb13f2dd54565076a76bf`，9个文件413新增/7删除；任务输入及旧任务目录未跟踪，未将它们当源码提交。
- c2原读AMD final5.exit=0、PID502971已退；日志SHA `878f936db40542d5538e03450407432732bf43d3c31945c5a9f36c78b9ec19dc`核同。真实provider3PASS、order1PASS、既有V3 block-final1PASS，不把大量filtered0tests当额外通过。
- lib check有Finished dev；`rh_engine/src/lib.rs` pub mod runner，确实编译runner。本轮未构建并验证最终新机实盘二进制；后续必须完整bin build/check。没有运行引擎或连接任何feed/RPC。
- 源码核实：canonical batch日志/closure后、try_signal_candidate前调用selected provider，原子更新quote store；selected source失败相应pair blocked，不fallback；UTC hour明确选臂；另一source同目标/同规模/同方向quote为paper。
- 关键不一致：report本地runner SHA00e9c0b0，AMD final5实际9fef6da7。c2拉原文件diff只有预算遥测：远端所有Sent→passed，本地仅Live Sent→passed，其他mode不适用；旧final5不能证明最新runner。三级已承认拷贝漏更新、保留原diff，正在correct sync+final6，不覆写旧证。
- pipeline cabdbd05/provider dc3bac15/core0e595cdd/replay10d5f383/typesbe794fd4/fixture7e83f2a8本地报告与AMD相同；这里只接受这些已核实现与枚举测试范围。
- 实際LIVE缺口：slack_blocks/slack_seconds固定None，Submitter会拒；V3/V4保留原quote路径但source-bound ticks/fee UNKNOWN，不能声称ArbExecutorV2两腿整体可发；现三个provider测试与手工Order输入也未证明真实Pipeline双源调度。
- c2静态config/watchlist.medium盘点：1181池（V2 48/V3 500/V4 633），544 token-pair groups仅4组有至少两V2池；这是仓库名单而非生产认证或机会加权覆盖，不能用pool数外推收益。
- 下一短单同受控codex luna high（资金路径例外）补精确runnerSHA/bin编译、既有V3同hash状态证明/真实Pipeline调用mock/slack来源与RPC请求限额；18:42Z报告SOURCE-PROOF，未扩大名单/hook或部署V3三腿。
- c2证据外置 `codex-t2/c2liq/v2-source-dispatch-c2-20261014/{amd-final5-original.log,amd-runner-final5.rs,static-watchlist-coverage.json}`；所有缺口仍UNKNOWN，无签发/真钱/停启生产。

18:2xZ后续证据修正：c2独读final6.exit=0，log SHA9123a2229c16a2106ada4e29b8e846e3f13441c0331268be191f41cd26305f25；完成corrected runner00e9源码targeted回归及full live bin check（有Finished dev/bin警告原输出）。原final5不计最新runner；下一SOURCE-PROOF修改中的源码仍须新SHA/新测试，不沿用final6作通行证。
