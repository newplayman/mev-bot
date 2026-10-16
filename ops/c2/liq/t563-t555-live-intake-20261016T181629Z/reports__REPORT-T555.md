[DONE] T555 启动/安全交付完成；20 样本 POSTHOC 批次仍在后台运行

## 状态边界

这份报告确认工具、测试和唯一后台作业已交付；不代表 20 样本门槛完成。截至 `2026-10-16T18:11:34Z`，已 exact BOUND 13/20，其中 T526 原样本 11 条复用，新增第 141、142 行各通过 calldata SHA/长度及 block hash 对账。eth_call/sim 阶段尚未启动，`BOUND_AND_ETH_CALL_SUCCESS` 为 0；14/20 门未达成。作业仍为 systemd user scope `t555-posthoc-ohio-head-20261016T173851Z.scope`，自动重启未设置。

## 冻结源、断点和报价算法

- 正式冻结人口 20 条：`POPULATION.jsonl` SHA `709eb8005a51452dc3c9ec106481214355f287182bef6a6487628855a83ec561`；targets SHA `a0926021b071af3f966e96a06f13e9b448bb835df81a419f6bc7748e6b593d33`。
- 原账完整复制到新 T555 账本并追加：2841 行，SHA `bee042b44d4db7c1a539fe5404ee3190dea135e7d698885511032f9bc0a9c55c`；carry logical=3544、raw seq=2921、累计 payload=1,695,425B。旧原件只读保留。
- 旧 11 条结果 SHA `8cb0cf8c172576fccabdbb1a5a23d991a01c47d45f64f594b4ddb8709af63a5c`，来源 130–140，逐条复用未重发。旧 raw 2,840 req / 2,838 resp，共 5,678 文件、1,174,315B，清单 SHA `4e18591f63fa090b42ffc264890c3dd1a92f75a9702cb72dadb5787239abc380`。
- 新增行 141：1220B，SHA `77160a4eba2806b4929cf2bfdee990f78190fea46097c5cf73eac65ec7c658fd`，与 frozen journal 完全一致；行 142：1572B，SHA `15072169c959fe2b688514e57ceb2acdd448f832618a2dcd131ccfaa27374a29`，完全一致。两行 block hash/identity 也通过核对。
- Rust 报价函数 `replay_target_state` 与原 T526 源按字节比较相同，函数 SHA `7595f6ee2698d4ab9c38c3cf28c4ee79e296d214d84717d69e292482e4abe3aa`。T526 frozen Rust 原源 SHA `1d8da10f1689f07a68a17e290d5abfb33c30476ab8089aeab3ed02b40ed0af81`；T555 源 SHA `1845584cae4487346ce747c675b3cbf307561af7393a1cc1c3e7a322e0d8bf1f`。10bps minOut/原 quote 参数未改。

## 验证和构建

- T549 健康/carry/O_EXCL 测试：9/9，rc=0；T555 路由/固定方法/预算/冻结人口/源函数不变测试：11/11，rc=0。真实 stdout、stderr、rc 保存在 evidence ROOT 的 `logs/t549-final-v8.*`、`logs/t555-final-v9.*`。
- AMD 构建 target-v2：`nice 10`、`cargo --offline --locked --jobs 2`、systemd `MemoryMax=4294967296`、swap=0；cargo rc=0。二进制 6,428,712B，SHA `915ad82953125fc30230ab721bea185e3bee83992a92af0d5500785939544681`。首次 `--pipe` 组合和 PATH 两次预检失败、一次 Rust 类型检查失败均保留日志；未覆盖旧目标，修正后以新 target-v2 编译成功。
- actual controller check-only rc=0。source/预算/测试/构建 manifest：`reports/source-run-manifest.json` SHA `28c6792e176f91d382c95ab3fce27d884952d3114c31ff1648e5bddcc5808670`。

## 实际作业和路由

- Mac controller PID `97870`；AMD runner PID `1628681`，启动行实际报告 `nice=10`、`RLIMIT_AS=4294967296`。精确 argv 在 `logs/controller.stdout` 与 `controller/controller.pid.json`；只按已知 PID 和精确 unit 查询。
- 历史/storage/quote 与模拟都只访问 family `192.168.3.111:8547`。Ohio 仅经既有 ControlPath `/Volumes/My Passport/Local-Migrations/codex-t2/cm-cliq-rh2-20261016.sock` 和 `ubuntu@18.188.1.151` 上固定 curl 读 `http://172.31.20.134:8547` 的 `eth_blockNumber`；凭据只按 `~/.ssh/aws-rh.pem` 路径引用，未读取内容。无 Ohio 历史数据请求、无 feed/public RPC。
- 截止快照计 8 次 Ohio head 请求，8/8 HTTP 200、curl/SSH rc=0；8 组 req/resp SHA 在同一 AMD 全局账本，原始字节另存于 evidence ROOT `raw/`。启动 health 样本：family 90280774 / Ohio 90280788（gap14），随后 family 90280802 / Ohio 90280810（gap8）；行141前 health gap9 和7、目标深度 70,578 / 70,600，均通过。
- 截止快照：logical 3991（新用 447 / cap 25,000，余 21,009）；seq 3368（carry2921）；payload 1,883,139B（余 266,552,317B / cap268,435,456）；raw 6,572 文件；账 SHA `4fb4cbd04f9fcaefc2949577063299e371e0fd1282bd12c8fc3b893d824dd562`。限定 16MiB/单响应、10rps 上限（collector 固定 350ms 间隔）、health 60秒暂停/两次正常恢复/15分钟异常终止仍生效。
- 截止时 `cd0_results.jsonl`/joined 结果未生成，eth_call 0/20。成功模拟不是实盘收益；本研究没有交易、签名、生产钱包锁/账本写、服务更改或生产节点操作。

## 下一检查点

继续只观察已知 T555 PID、精确 systemd unit 与 append-only 输出；达到 14/20 exact BOUND 且 eth_call 成功、20 条结束、预算到帽或健康闸终止时记录一次新状态快照。不得重启、重发已核 raw 或放宽阈值。
