unattended, do not ask Proceed
# R040c 离线 Python 接收长尾优化，阶梯v2第1档
执行器 agy gemini-3.8-flash-medium，单档仅1次；开始2026-10-10T12:58:28.207984+00:00，总预算60min截止2026-10-10T13:58:28.207984+00:00。用户明确R041/R040c，不阻断R041。仅离线代码与测试，真实执行后续另需一级指令/用户确认。
CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r040c-python-tail，branch liq/r040c-python-tail，base ae23cb9384cb31252987639eed53966fde8eadf1（一级12:58Z接受R040b2）。唯一writer，禁止改其他树/分支，根未合此新候选。
任务：把match→Python接收p99从17ms降至≤2ms。可尝试sys.setswitchinterval更小/减少重复hex→SHA/读socket方式，但保持terminal fail-closed/队列有界/后台seq progress/2s close/flock和approved runner逻辑；主线程直读不能让30s cadence期间不读取。presign/ARMED/stale/cadence/send/journal/fee/nonce/RPC/签名代码不得改。最小改provider、factory必要配置、bench分析与必要tests；Rust逻辑保持ae23cb93：已接受16MiB解压上限。
用户允许移出重复calldata SHA热路径为抽样/事后核验；必须明确校验位置、样本策略及失败处理，保router/selector/timing/jsonschema/版本检查，不能关闭全部校验或造样本来达标。优先量测最低风险switchinterval调整，若修改进程global switchinterval需有配置bound/恢复旧值测试及多source生命周期解释，不把环境副作用藏起来。
旧Ohio1x数据外置 /Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R040/ohio-run-1213/，CPU Neoverse-N1；Pythonarrival→consume p50/p99=736307/19729376ns，match→旧标记Python_receive(实际consume) p50/p99=528448/17137260ns，原样本缺JSONparse分段值。因此必须保存实际reader record-ready/parse-end/queue-get/consumer-end各mono ns，区分'真socket接收'和'runner消费'，主目标对比旧match→consume同口径≤2ms，同时列match→reader-ready。不能重命名指标偷换去掉排队。每事件(seq/hash)保raw，计全部13778事件；帧17509，分母不足/漏事件不能给通过。

## 数据与benchmark阶段
本地原R029raw /Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2/feed_raw/feed_20261009_21.raw.gz SHA9a6751c35daf52c064e9cdb5a28110751ccf5403261304108a3f1c939325a343；summary同目录SHA7b3c907cc81576664d7605b5c5d3721fdacc718042746be6700516e7730dc092。trusted registry外置R040/registry.json，SHAce814c84d5aa6a3bc5205ee1cafc533a30accd315d0f72c9ccc9a51ea8aeb70f。17509frames/82818 tx/13778unique/245errors(179trailingRLP+66creation缺to)与Rust/Python全oracle一致性不能回退。不要改旧artifact。
同机Ohio1x按原始间隔约1800s，最终精确源码+二进制SHA必须和本次测量一致，不可开跑后还改所测provider或Rust。Rust复用已接受ae23cb93静态aarch64-musl binary SHA a0b2bd47c34542ece326b7d6fbe21a406c51135c88b2ffe1b22f6a987326a33a；从现有构建路径复制到任务私有immutable路径后核SHA，不重新编译/改Rust；当前构建路径为 /Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-feed/aarch64-unknown-linux-musl/release/r040-rust-feed。SSH只引用~/.ssh/aws-rh.pem，对Ohio3.18.104.246只在 /home/ubuntu/ohio_research/r040c-offline/<run>/准备离线文件/benchmark，不触~/rh；无需安装节点服务。私有socket/测试lock避免真实feed锁冲突，本任务不连feed/HTTP/RPC。
**长跑必须根启动**：你负责先完成最小实现、本地fake/短replay/profile、冻结候选源码和SHA，准备只读bench脚本及部署文件目录与RUN_PLAN.json（ssh目标、cwd、精确命令、sha、OUT_DIR、timeout≤1900、CPU/version、输入路径、产物名单、scriptSHA；无token/key值），然后立即t2-notify '[READY] R040c BENCH' 告知根安全扫描并实际启动Ohio1800s有界长跑；不能自己启动长跑、不能只写脚本声称基准完成。准备目标≤25min给余30min回放+5min收尾；到时缺实现交FAIL及原测试/错误，不模型监督PID。
完成Ohio后根转回产物供你收尾分析，不改已测代码。diff+Ohio1x raw结果/p50/p99原因剖分+完整测试stdout/退出码/sha/<=25行报告交一级审；目标未达也可交如实候选，禁止粉饰。代码测试pytest原78项含需要R040_TEST_BINARY真本地Rust进程，共60+18，不改无关旧失败。root只抽核，不让根跑全套。

## 禁止和输出
禁止真实feed/RPC/secret读取/签名/广播/资金/~/rh/live_key/实盘引擎、生产服务/systemd/cron/路由或18.191.158.48；禁止rm/rmtree/unlink删除文件/目录、reset-hard/forcepush/改别人分支。文件/编译/缓存全外置；CARGO_TARGET_DIR独立 /Volumes/My Passport/Local-Migrations/cargo-target-liq/r040c，大产物 /Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R040c/，TMPDIR外置。
源码结论只机器结果与可重算判据；不预先写PASS。失败只试本档1次，spec歧义/几行小返修原预算中允许1次；未获root新任务不可升级/改模型。完成/受阻/READY通知工具 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify，分清真正完成与待基准。不要读取任何其他会话/环境凭据，Git只自身路径commitclean。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
