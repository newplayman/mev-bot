首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不签名不发送不部署不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：agy2 gemini-3.8-flash effort high；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。

# T348 v3-independent
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-v3-independent-retry-20261016T033736Z/evidence-20261016T033736Z
AMD_REVIEW_ROOT=/data2/liq-v3-independent-retry-20261016T033736Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/v3-review-retry-20261016T033736Z

任务：T350（业务T348）影子v3非作者审，第一档agy2 gemini-3.8-flash effort high，第2次连接重试，本候选仍第1轮质量独审。前次PID54495仅服务端500 INTERNAL/grpc2，无交付，不算通过，不伪造原件。原审查要求不变。你非作者，作者为一级派Sonnet，准确模型/PID无独立证就UNKNOWN，不沿T341错误model名。不改候选/部署包，不联系live/Ohio，不探测或连接真实8548/9642/官方feed；0新链RPC，只读SSH AMD与新目录离线原测试/loopback允许。只审v3；一级另有v3.1作者，不重复实现。20min交实际文件，不出计划后空退出，不转派后台模型；同任务审查最多2轮。
候选AMD ROOT=/data2/liq-g2-stagec-v3-nodestate-20261016T0234Z/，src-copy/worktree/rh_preexec等与w/哪个是生产源先按包/原SHA证判定，不猜。out/SHA-v3-final-src.txt SHA1ad391b0579a73847218c94290d1f4a3f5c5adadda75620598fc32fc8375bc8a；包deliver/g2-live-shadow-pkg-aarch64-v3nodestate-20261016T0325Z，SHA256SUMS 89d56725258336eefd2ca806cab80432017aa7c9df9fd7407471b2c4c47cbef9；bin ce33e21a90a3da2af573412d874e2c1c127537bf5a3f529c90920d10107426a9。out/TEST-lib-final2.txt SHA9c61c209a9029ab2d4aabc0e24e1e88cf48ace42c91f4aa9bd95c72160744ce5(94测)；out/V3-LOOPBACK-TESTS-final2.txt SHA4d1ee269692b588e2ab2a48a3446462e1e44d1388bfb17cdd2c50dd9bbcaaab0(52loopback)。原语期望6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14。
v2独审根纠正参考本主树ops/t2/cliq/REPORT-T347.md及ops/c2/liq/t347-v2-final-intake-20261016T031053Z/。旧候选/data2/liq-g2-stagec-live-v2-20261016T0200Z只读用于diff。那次3组raw SHA误报，任何新SHA都从原字节实际hash，不抄旧review。实际部署runtime原件/data2/liq-deployed-runtime-adc63869-20261016T023512Z/runtime.bin=14231B adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4，req/resp原件同目录，可信只是历史getCode，非当前health。
必须逐项审，发现一次汇总给root，不直接起跑：
A. v2三阻断修复：slack启动范围1..16默认8，block与deadline均checked_add超限UNKNOWN不产候选；真实runtime读实际adc+SHA断言且生产encoder V3→V2/V2→V3逐wei、旧空key拒、minProfit/owner/fee/过期负例。模拟仍mock池/Morpho/代币/ArbSys只能作ABI组件，不称真实池/含L1/税生产证；无需逼出正收益。取证同块用create_new唯一名，失败/重试不会覆写其他证据或扩大40帽，summary同样新文件，不删旧文件。
B. 8548客户端审源码/回环：只允许自家172.31.20.134:8548与测试loopback，唯一发送帧为newHeads，单连接/主机账本/rolling6-soft4/30→600s/4xx永久停止且跨重启保留；不能因为下游慢而断连，丢帧有计数。8548止损只停nodestate而不是误称所有进程停；生命周期对上用户裁定。任何真实8548探测一律禁止，端口可达/导入时差均UNKNOWN等正式影子。
C. nodestate：EIP1898 blockHash+requireCanonical精准N，hash/N/parent/seq/reorg与feed同boot单调时钟；乱序/缺块/同号异hash/错误批id/缺字段/零slot0/旧health都UNKNOWN不产候选。不混N末状态与N−1或feed-prefix，测量符号head-feed明确，缺配对不填0，丢帧与无候选全计分母。V2 slot8/V3 slot0+4真实layout按注册池型，不猜。receipts模式和all模式是否等价边界，触池不在宇宙漂移计数、origin字段标node或fullexec；now<=N+8，合成签名和0提交保持。
D. --test-fake-exec-sim默认关，start脚本任何路径不传，未知flag不能自动回退假gas。gas实际executor字节码执行、missingcache/revert失败不fallback100k，margin与整型溢出严拒；RH L1未证不当pass。eth_getBlockReceipts等只读method精确白名单，无eth_send/sign，endpoint/redirect/proxy权限不扩。
E. 源/包绑定：6包SHA逐核、源码finalSHA实际存在/字节一致、原语未改、aarch64静态不在AMD运行ARM，不在live编译。现宇宙严格仅2fixture池，所有would/天无代表性，仅部署测时与RTT；不以94/52mock覆盖所有K1。冷暖/节点批处理前后计时分报，不用旧样本拼20ms/5ms。
F. start/stop/helper脚本禁删、禁宽ps/secret变量值暴露，new0700目录、新run，旧STOP不启不移除，feed9642已有连接则不第二条；RSS1200MB/load持续1.8/submit!=0/节点pause>1min/DIFF>2%hour或3连规则仍生效，账本兼容不同connector用途。不进行生产预检，你只审，root审过再实盘预检且起跑前报一级。
原94测试/52回环先扫描测试自动清理风险，再在AMD你全新唯一目录用已存在release测试二进制定向复跑关键新增负例；完整重跑有新变化才做，不在原ROOT写cargo产物。若需新编译，复制到新审查ROOT、CARGO_TARGET_DIR新/data2、nice10/-j2/≤4GiB、offline--locked、不下载依赖。
交付review.json/REPORT<=60行、命令stdout stderr真实rc、至少3原req/resp逐字节SHA/id抽核(可用已存raw但不要只读head200B)、源依赖/输出manifest(最后一次写新文件名，只写一次，不能反复覆写MANIFEST)、原反例原件。最终每个结论由判据算；根不会采信你的自判词。明确只针对当前2池v3数据测量准入，真实发送/部署链上合约不在scope。
