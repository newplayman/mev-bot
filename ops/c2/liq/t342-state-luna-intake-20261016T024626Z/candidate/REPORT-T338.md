[DONE] T338 状态布局与 append-only 窄修

作者：codex/gpt-6-luna PID=99692（dispatch.json）；复核：作者自复核，非独立审查。
按 4/37 状态字段、0/37 adapter、0/37 tax、0/37 金额窗口及 0/37 quote 判据计算，结果码=NOT_READY。
负向结论可接受且可能是预期结果；本次由 quote=0/37 与结果码=NOT_READY 生成。
V4：13 个 pool 在表列 N−1 读取 base/+1/+3；receipt Swap poolId 匹配 1/13，+3-liquidity 与金额边界通过 0/13；金额边界可算 n=1，档状态=DEGENERATE。
部署 StateLibrary 源码 SHA：UNKNOWN；本地 source/window.rs SHA=9f70ab1c765ddef9b3e22270f4df8bfde5111fc327d740e78b1631c3ac63a0d8，仅研究实现。V4 bitmap/ticks 缺 13/13。
37 行判据：state-data=4, adapter=0, tax=0, amount-window=0, quote=0；分母=37。
DEGENERATE 档：v3_window:n=4；该档不进入 tier-rate 汇总，37 人群仍保留完整分母。
V3 窗口：4 行由 4 个窗口按字段/5连续words/tick计数/current tick 变量计算；金额路径模拟未运行。
V2 fee getter=6 条 raw；unit=UNKNOWN，simulation diff=UNKNOWN_FORMULA_AND_INPUT_PATH_NOT_RECONSTRUCTED；旧硬编码行未用于复算。
剩余未知 PoolKey=11；逐项及 37 行缺项见 out/readiness_37.json、out/unknown_11_resume_plan.md。
原始 RPC 独立抽核：3 条，req/resp SHA、id 检查通过 3/3；逐条行号与参数见 out/rpc_sample_audit.json。
采集：AMD RPC 只用 127.0.0.1:8547，共享 pacer；slot3 raw SHA=b242f45c980f25c2531971fc02906849fb866bd05a93d17d5b1ad44960c2e7e4；所有新 AMD 原件保留在 /data2/liq-state-layout-luna-20261016T021614Z。
离线新模块测试：8 项在 3 个新目录复跑，最后一轮 rc=0；stdout/stderr/rc 原样见 command-events.jsonl。
旧脚本扫描：FORBIDDEN_TOKEN_LIST_LITERAL_ONLY /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-missing37-state-repair-r2-20261016T015538Z/evidence-20261016T015538Z/tools/build_r2_deliverables.py:37；AST 删除类调用=0；旧 checkpoint 覆写行=[201]。
原 R2 raw/9 receipts/6 fee getter/13 V4 原件均保持只读；未跑 11 keys 长扫描，未启动 feed/WS/后台服务。
金额窗口的 PASS/未穿窗不作声明；tax 与 adapter 分开计数。
风险/未决：StateLibrary 部署源码源 SHA 缺失；layout 只在满足独立事件边界的条目上通过；其余逐池标 UNKNOWN。
续采命令草案与预算/新路径见 out/unknown_11_resume_plan.md；草案未执行。
测试源码/输入/原输出/依赖 pin 与根 SHA 清单见 source-data-sha256.json、MANIFEST.json、ROOT-SHA256.txt。
