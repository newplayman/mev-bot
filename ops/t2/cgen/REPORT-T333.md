[BLOCKED] T333 T330窄修源码/局部raw接受，非作者high已派；未完成起跑前闸
- T330作者89657实901.520s超时退出，worker.log19B，但实际commit586e587e6f94e081037711d6e1a21a79102ac11a/WT clean、源码/测试/5项raw已落，不是零代码，不采用“整体PASS”判词。
- gen SHA e2b049300be8ca4fabab70e302218e217871de3e33baa09e1d5dd03b1ac68d65；根逐20源map核：19原字节不变，唯一gen变化。实际git diff base→candidate +3/-1：相对lazy import/ImportError绝对fallback/冻结validator调用；总4行，未改其他reader/锁/帽/pause/写入路径。新增559行指定测试，不改paid/S0/transport/host guard。
- 作者报告DIFF.patch0B、RESULT diff0明显错误，拒该项判词；原测试test01仅marker不真算范围。已直接核实际diff范围，不把metadata错误算业务超界。
- 固定5项实际stdout/exit0齐；9步raw直接核：前6调用均无异常，三真实writer两轮交错；旧严格loader在step2/3/4/5/7/8拒DIVERGED，冻结canonical loader9/9接收，step8真实gen调用因pause拒EndpointPaused、step9非drpc仍保留pause。只离线顺序交错，不声称并发压力验证。
- 13缺/坏JSON/NaN/负/bool/未来值拒及cursor严格反例由作者指定测试报告，独立raw待复核；5项绿不能替代非作者审。AST实际删除调用0；guard monkeypatch赋值不当成删除操作。test generator多次write_text覆盖同名报告，违反保留失败原件要求，现有证据保留且禁止再覆盖；独审只在全新OUT运行固定class，不运行原artifact主函数，重新留stdout/exit/≥3raw/实际diff。
- 非作者第1次：agy2 gemini-3.8-flash effort high PID10629/retained99233/900s；WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-t333-pxs78o78；OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t333-shared-read-independent-pxs78o78。只读审源不改业务，同时复核package/direct import、20SHA、完整pause与锁。
- 后续：非作者ACCEPT→新20源包→实盘机0RPC共享loader实际读取（只读，不执行生产wait_and_dispatch）→新起跑包(新gen+WATCHd356+当前cursor/gap前缀SHA)交一级；未审前observer保持停。T332 GraphQL独立分支不混入。
