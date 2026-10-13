[DONE] C036-HIST最终部分验收并转只读待命；不再修补/派新单/启动抽样计算，保留已证与UNKNOWN。

- 执行器63641已退出，commits2c7fb516/5cc1eb2a/3a415de8（自有WT，未合入主线）；c2复跑实际41PASS/0.28s，原26旧测试不充新交付。
- 2000窗口manifest SHA b9330a7ecd044126b5c37362f6f3e24c37f8e45a41a4f1ebd6f427c948e15b4e；人口框架15680/15个层，2000独立window_id，逐层Nh/nh/概率核同。分配旧金额0:726、<100:642、100–500:41、500–5000:112、≥5000:51、UNKNOWN:428；是计划，不是2000个验证结果。
- 随机窗口实际完成0/2000，窗口提及候选556486上界不是unique tx实数，不拿其作人口或频率；执行器估每tx3RPC/1s最长19.3天，只能说粗上界，不启动新作业。原23完整人口仍UNKNOWN。
- 历史目标head−100/receipt canonical block核相等、实时≤10s保持有代码/测试；真实四笔小样本3闭环/1库存拒属于执行器已有只读输出，不视为2000随机样本，不外推经济频率。
- CI未接受：非全查层Nh10000/n10全negative，partial_identification_ci返回lower=upperCI0；正常采样没有证据排除人口有正例，零样本方差的normal区间不能声称保守95%覆盖。UNKNOWN端点权重设计可保留，采样CI输出不用于R046。
- runner未接受后台启动：RLIMIT_AS8GiB而非4GiB、没有self oom1000、SerialRPC min(1,interval)允许参数<1s、新DB未复用875/receipt关联；小测试通过不解除这些资源/成本缺口。没有在跑长抽样，按新裁决不再返修。
- 原875/938056 checkpoint及43/28/27/16基准人口/UNKNOWN全部保留；未证经济频率/原23/q/净收益，不出年期望、不将未知记0。无生产或用户节点起停。
- 证据外置c2liq/c036-historical-sample-20261013/{windows_srs_seed20261013.jsonl,c2-final-readonly-audit.json,c2-final-tests.log,codex-r2-launch.log}；数据/分支未删除。降只读待命来源一级17:40/17:55+PROTOCOL用户决定，取代继续补人口指令。
