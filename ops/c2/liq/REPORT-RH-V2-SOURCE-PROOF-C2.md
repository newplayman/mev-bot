[DONE] SOURCE-PROOF aeef6968/083f0cd2 部分验收；source-bound V2/V3及列举离线测试通过，不接受V2实盘整体就绪。

- c2原读AMD final10 logSHA c98d4c73/exit0，7 snapshot+5 Pipeline测试；final12 log e73b9f56/exit0实际10预算测试；final13 log8f068599/exit0/full live-feature bin Finished dev。final11默认feature E0599的真实失败及修正保留，不以退出替通过。
- final10 pre/post正文七个源码/manifest/lock哈希相同（前清单有注释所以文件SHA不同）；runner76a5c203/provider156cd59c/pipelinee7631c24。final13 pre/post均runner0cc9f786。当前后续任务dirty不冒充这几轮冻结源。
- final6没有同期pre/post manifest，三级已确认不能事后回填“同SHA”；其原exit/bin编译事实保留，最终版本证据用本轮明确冻结清单。不得用final6作为最终运行源钉证。
- 实现抽查：V3 slot0/liquidity/fee/tickSpacing/bitmap/initialized ticks用同blockHash requireCanonical读取，原子安装实际tick window与fee源；bitmap-growth/call上限/混hash/缺状态拒。所需quote window有界，未证明任意跨窗口规模。
- 真实Pipeline targeted mock覆盖selected-source/no fallback与双source目标hash、V3窗口与既有mint/burn路径；二级未现场重复重编译，不额外报不存在的pass。
- 请求预算是进程内provider分source token bucket跨batch，node600/min、remote60/min(1..600配置)、单batch192；重启重置、同host其他RPC worker不共享、实际厂商额度UNKNOWN，因此不能叫主机/IP合规证明。默认provider disabled，未连接真实RPC。
- 当前V3 alternate paper quote、V4状态证明/真实生产名单覆盖、quote→执行slack及节点initialsync健康仍UNKNOWN。没有完整R2 A/B捕获分母或现金桥，不能凭测试KEEP/开实盘。
- 新实质断点：runner FeedTx只喂FeedArrivals计时表，actual candidate仍由canonical node logs构造，不能标signal=official_feed；单连接/owner source frame亦缺。下一短单已要求显式闸断并补真实slack输入，不用自报常数/标签填满。
- 同受控codex luna high资金路径例外已续 SLACK-SIGNAL，截止18:58Z，filewatch37725/deadline37738；仍只代码/离线AMD测试，不sign/send/deploy/新feed/节点机。
