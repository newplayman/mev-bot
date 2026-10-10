# R040 Rust feed sidecar 离线开发
开始 2026-10-10T11:30:43.279708+00:00；硬截止 2026-10-10T12:30:43.279708+00:00（60min，不延期，截止冻结已有交付）。用户明确指定 luna medium。
CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r040-rust-feed；branch liq/r040-rust-feed；base4cae121f0a2086e0b6bae684e178d72ad4719cbf。独立新执行器，单writer。中文报告、英文commit。
最新一级裁决 R040：Rust sidecar持唯一feed，Python控制器与发送逻辑维持批准fdbc8049。本轮仅离线，不真钱、不签名、不feed、不RPC、不读任何密钥/token文件、不碰~/rh、rh_sender、live引擎，不生产服务/systemd/cron，不删除/forcepush/reset/改别人分支，不18.191.158.48跑code agent。只引用SSH ~/.ssh/aws-rh.pem登录Ohio3.18.104.246做授权离线部署/benchmark；执行器本身在本地。

## 实现边界
1 Rust收帧→deflate→L2 message→RLP signed transaction→router+selector匹配。优先复用 git对象da242df2:rh_hotpath/src/{feed,ws,rlp}.rs；rh_hotpath/Cargo.toml相关依赖可只读gitshow。当前主树不存在该crate；按需最小移植/复用到独立本任务crate，逐文件记录来源和必要变化，别导入liveengine。可建rust_liq_feed/，增加Python scripts/liq_wsnet/r040_sidecar_provider.py和tools/r040_*、tests/test_r040_*。
2 时间 recv/decode/match = Linux CLOCK_MONOTONIC原始ns，直接和Python time.monotonic_ns相减。事件包含seq/tx_hash/to/selector/calldata SHA和现provider兼容字段。Python新TriggerSource next_event(deadline)/latest_seen_seq/close(+connect factory兼容)，config可选择sidecar；仅修改r028_feed_provider.py工厂必要接线，不改runner/funds批准控制器逻辑。若确需改runner，先明确阻断/最小diff提出，不擅改presign/ARMED/cadence/routes/journal。
3 Rust持唯一 ~/ohio_research/liq-feed.lock flock；Python sidecar模式不得再打开feed/重复持锁。close≤2s退出和释放锁，保留锁文件。不移除socket/锁文件以绕互斥：私有新run目录/socket路径；无法安全占有即拒绝。全帧seq进度/heartbeat要更新latest_seen_seq，包括非匹配帧，避免只match导致陈旧seq闸门退化。同帧多个match缓存有界且不丢；明确dedup与原provider一致，拒非法时间、消息/协议版本、超长报文、seq倒退等。
4 fail-closed：sidecar崩溃/EOF/socket断开/queue满必须停止消费新增trigger，不静默fallbackPython feed、不自动重连重启；武装但从未发出的按批准controller既有退出逻辑 NOT_SENT_DISCARDED；fake真实journal E2E断言零send且close退出。socket背压/阻塞退出有界，不可仅测试fakequeue。坏帧/解码报错显式保留错误/计数，不能跳过当一致。

## 数据与验收（不能省略）
R029全部17509帧：本地 /Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2/feed_raw/feed_20261009_21.raw.gz，SHA9a6751c35daf52c064e9cdb5a28110751ccf5403261304108a3f1c939325a343；summary同目录 SHA7b3c907cc81576664d7605b5c5d3721fdacc718042746be6700516e7730dc092。
Ohio原始数据 /home/ubuntu/ohio_research/r029-phase2/run-20261009T210800Z/（只读复用）；新benchmark产物仅 /home/ubuntu/ohio_research/r040-offline/<run>/。本地编译/临时/输出都外置盘，CARGO_TARGET_DIR=/Volumes/My Passport/Local-Migrations/cargo-target-liq/r040；TMPDIR外置，内存≤2GB。不得安装/修改生产服务；toolchain缺失如实BLOCKED并交已完成源码。
匹配集合用冻结R037-G018-EVIDENCE.json trusted_registry，与Python当前decoder/provider执行完全同一router+selector规则，tx_hash用Keccak（不要误用SHA3-256），calldata用SHA256。Pythonoracle直接调用现有R029 decoder+signed_tx_fields，不另写预期；输出完整Rust/Python事件多重集合(tuple hash/to/selector/seq)+差异明细（包括重复）及SHA，100%一致=双向差异0。报告17509实际处理/解码tx数/unique数/eligible数，非用历史数字硬填。
Ohio离线benchmark必须真跑，只读原始帧，不连feed。报告CPU型号、Linux版本、工具链/二进制SHA、debug/release、命令与exit、帧数与样本分母；Rust每帧模拟replay arrival→match p50/p99；同机socket Python消费端arrival→事件收到总延迟p50/p99。离线recv是当前回放注入帧时刻，不能拿20261009历史recv时间减20261010mono；明确离线假设/每帧与匹配事件不同分母。零匹配帧仍计decode/match耗时；测真实unixsocket而非fake函数。目标≤1ms，如未达或p99长尾如实报告。
必须 cargo test、新Pythonfake fail-closed（断链/overflow/阻塞close/坏时间/最新seq非match进度/多事件缓存）、原60测试：tests/test_r028_trigger_runner.py tests/test_r028_funds_path.py tests/test_r037_offline.py，保存原stdout+命令+exit；不修无关仓库旧问题。

## 交付
冻结commitclean；相对base完整diff（含新增文件）+diffSHA；文件SHA manifest；一致性JSON/双向diff、Ohio benchmarkJSON+stdout、测试stdout、≤25行作者REPORT-R040.md，所有报告数字从机器数据产生。审过之前不合入根、不执行真钱。完成或预算/实际阻断后notify三级[DONE]或[BLOCKED] R040（commit、counts、bench摘要、报告路径），立即结束执行器；不要模型常驻监督。可使用有界脚本完成编译/回放，后台不能只写脚本无PID/输出。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
