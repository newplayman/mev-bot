# T303 阶段C真实WS客户端源码非作者high审，架构无关/0新RPC
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/Delete File/os.replace覆盖目标/Path.replace覆盖/覆盖重建；所有产物新唯一OUT追加，临时目录mkdtemp或Rust keep/into_path只建不删。禁宽ps/args/cmdline/environ/凭据搜索转写，仅已知PID安全字段；禁secrets/生产key/真实签发/部署/LIVE/STOP/生产锁/账本/服务/节点~/rh/AGENTS。AMD仅/data2 nice10/≤4GiB/-j2，0新RPC/0外部或9642/官方feed连接；测试仅loopback/UDS，socket默认拒。单一模型前台交付，不派后台Task/Agent/子模型，不只计划，不请求再确认；modelgemini-3.8-flash原生efforthigh，档1第1次。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。


任务：非作者审 d3-111-claude:/data2/liq-g2-stagec-live-20261015T220500Z 新WS/状态拉取/影子客户端源码与已有loopback证据。第一档agy2 high第1次，0新链RPC、0真实9642、0官方feed、0提交。不能对实盘机操作/探测；只SSH AMD读原件。首句边界：仅一条已验证路线，不代表可营利/快线打通。
一级已核实实盘机aarch64/2vCPU/3.8GB，交付x86不能跑；原作者正在按R044A先例Mac build-std musl+zig离线交叉编译（不下载）。你只审架构无关源码，不编译ARM/不安装下载/不另起作者，不要求原作者暂停，不改候选或交付包。若原ROOT变化，冻结所审源码SHA与变化记录，不能把未来ARM二进制冒成本轮已审。
一级已核9642当前0连接、无r040；R4 PID1665321不占9642。这是一级现场事实，你不得为了重复核事实建立连接/登录实盘机/停止R4。旧交付文档若把R4在跑当成占9642，列文档误口径，不擅改服务。

冻结入审：MANIFEST.json a8c71e598942dfaf995c401f07ff50757679fc49c74ff1c68fc4caf78057dc16，RESULT0b9f2e46b113668cb13c75d288d18b2145bda6902d735381757432cc7c1e1919；1362条清单。父Cbc7e30d2，S runtime4318178eede9d83577fba0e12b5c1c15a291527609e4044b4f3d67a1e910c633不变。
新源在src-copy/worktree/rh_preexec/：src/g2_live.rs 4def458b5d544669c5e4d26e6fc30ce22567352b89e2840676e1a85d46cddf3f；src/g2_live_ws.rs cd132ca4c5e13b6cb763ad4fe4c9c7c78d99c4832e4b11cd5301118c9785f599；src/bin/g2_live_shadow.rs 0f5426d73198c42437943f934dfe0b2c7b2e39a9b4d4e25c430b41d84f70ddf8；lib95c807e2、Cargo.toml3518704d、Cargo.lock e8dd414c（宣称仅8个依赖边新增无第三方包），原锁8bb786b5保留在out。
x86 release895c76bbb3e80ebce5a0ad4b64bafa56685f9ed95a962ad2283b46281e9a0f01，只用其既有回环证据；ARM ELF/ABI/目标机启动未验证必须独立列，不以x86运行取代。

步骤/判据：
1. 先grep新增/改动source、tools和deliver脚本/diff中的删除/自动清理/覆盖API及宽ps/pgrep-f/cmdline/environ/签名字节日志。HashMap::remove和字符串replace不当文件删除；测试临时目录只mkdtemp或Rustkeep。发现真实硬线立即列file:line，不因实质实现有用藏掉。原依赖重复快照不扩散扫描/不读secrets/不打印synthetic signed payload。
2. 核1362清单与全部sourcepins；src-copy/Rust src实际目录按原件确认。Cargo.lock逐package差/8边有无第三方新增；runtime/签名/意图/额度原语SHA不变。核新lib模块接线/CLI实际走到WS/REVM/CycleSearch路径，不只fixture实现。若manifest仅二进制因交叉编译变化，审base source固定SHA并记录，不给新binary证书。
3. WS客户端：解码binary/compression/JSON、大小/压缩膨胀帽/分片/UTF8/截断/未知类型/seq-gap,parent/reorg，收帧时立即mono时间戳；单读线程无解析阻塞、慢消费者不重连/不丢队列悄悄算无机会；队列/内存帽/3.5GiB看门狗/缓存entries溢出停止或重置有实证。
4. 连接账本主机级锁：并发1/滚动小时≤6/首败30s→后续600s/任何4xx永久stop，JSON401/403/429亦不能漏；失败进程退出后账本复用不绕停，写法不得覆盖重建/删除游标。预算是尝试open含失败，不只成功。用户官方feed禁新开，client只自家9642（本审仅回环）；RPC只自家8547，无第三方fallback，socket allowlist有据，不能为健康探测开9642。start/stop仅已知自身PID/安全字段，不扫宽命令行/误杀R4，不systemd/cron/节点变更。
5. REVM首触批拉：节点缺失/错误不能当zero；只有code0x/bal0/nonce0完整响应才known-empty；blockhash/固定块N-1绑定一致，ArbOS每块刷新失败整事件UNKNOWN；prestate只mock对照无权用于实盘未来值。真实dirty来自已commit存储写、不把冷重同步全宇宙当触及；每环含dirty，tick/fee/layout/tax无证failclosed；unknown不能净0或无机会。
6. Gap/Reorg/首次状态cold resync的边界和epoch、跨块累积与audit对账DIFF重置；目前整块执行后每feed消息搜一次，不称逐tx已做。真实live没有competitor oracle，事后audit不能被写成签前正确性闸；mock未取账户返回0风险、ArbOS只有unit和合成对账限制都应保留。
7. 660s w/e2e-final-main：原5180events/28dirty_hit wouldsend/control0/submit0；原release62tests命令stdout和exit、短例w/shorttests-final与w/t8-startscript原证，慢消费者无disconnect/403永久停+第二次不连/并发/auditMATCH-DIFF/STOP/拒非shadow或key入参。尽量只重算原件，有必要局部复跑在新OUT副本+回环/UDS allowlist，禁完整660s无必要再跑、禁重构。
8. 时延必须含queuewait与冷拉取：空块3673不能冒真实tx全链；Extend有tx1094中的recv→end p50约9.4ms/p99约194ms，候选28 cold含p50约163ms，无冷8.65ms只是单列不能称端到端达标；tx签名验证6ms/冷批依赖层未知真实RTT。上游→我方UNKNOWN/publicACKUNKNOWN/本地loopback不是20ms实网及格。重复fixtures不冒独立块n。
9. would-send仅本地quote，gas100000固定假设未精确模拟，fee/token合成，真实利润/日计数未知；88770401及>1%必须quarantine而非已核利润；真实零税用户token上下文未必齐，不增实盘放行。

交付本地 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-stagec-live-source-review-20261015T234246Z/evidence-20261015T234246Z 与远端唯一 /data2/liq-stagec-live-source-review-20261015T234246Z：review.json（逐项数/结论/file:line/SHA与阻断/不阻断限制），REPORT-CN≤70行，source/审查原件manifest，原check命令stdout/stderr/exit（未知不填0），真实派单PID/specSHA。用实际模型gemini-3.8-flash+efforthigh，不把报告生成子PID当模型PID；不借旧根目录规约SHA冒本派单SHA。
20min检查点，≤35min交已核与未决。最终裁分SOURCE_SHADOW_SAFETY、LOOPBACK_EVIDENCE、ARM_DEPLOY_READY（必待原作者ARM包独立核）、PRODUCTION_CLEARED（本单禁止）四项。不修改候选/不实际启动生产影子/不发起新RPC或9642。负结果可接受，先实际执行而非只计划。
