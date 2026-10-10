unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
一级2026-10-10T16:13Z在本会话和INBOX已批准本档40min，立即执行，已不需要等待预算确认。每档只试1次，截止由独立wrapper启动时写入dispatch.json并强制2400s终止。只离线开发/fake测试/构建，根收到交付验收后才起Ohio900s/7200s。 禁止真实交易、资金、钱包/私钥、live/run、RH_LIVE_ARMED、删除、reset、生产服务/节点配置更改。只改指定自有worktree；不碰18.191.158.48/Ohio~/rh。不自跑第三方RPC/真实feed。临时/构建/数据仅外置盘，共享cargo-target-liq。每个executor独立PID守护。
第三方免费RH RPC统一readonly gate，所有请求含batch元素≤10rps（滚动≤9留余量），429/quota锁存停止并notify，不换端点/付费/重试规避；所有方法只读，密钥只能文件/env引用且不打印URL凭据。无真实feed，本轮feed到达UNKNOWN。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
A执行档位gpt-6-luna medium第1次，base fc6779f7；原flash-high实际交付不可运行，详见R044-FINAL-PACK-REVIEW.json。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-shadow-a-luna，不改旧A。
1. 第三方状态源必须完整：默认官方RH https://rpc.mainnet.chain.robinhood.com，启动查链4663；HTTP→本机WS bridge也受同gate预算和quota锁存，真实更新/gap/backfill/reorg清晰；禁止回落到Ohio本机节点状态。使用fake服务器端到端测试HTTP/WS。
2. 修900/7200 runner：外层timeout960/7260实际生效，保存engine退出码，cleanup trap仅终止本次子PID；目标900s、实测≥850s/状态区块更新/gap/两腿tri启用/错误/禁方法/资源证据全面决定PASS。提前exit、0状态更新、forbidden、错误链、缺summary、429必须FAIL。长任务只交pack。
3. CPU/RSS每10s：引擎收到状态时刻而非dequeue/flush打单调时间戳，两腿tri均record decision ready；持续三次>80%先可靠写证据再停止仅自己engine、缩表最多2次新900s，保留三轮独立证据；2h绑定实际PASS watchlist SHA，不按文件存在猜选。sampler正常flush与监督cleanup不能竞态。
4. A/B冻结字段：两腿/tri完整token loop方向、V4 manager+poolId、state block、gas/net单位/旧tax freshness；历史tax未验证不能当当前真值。B旧tree只读wt-liq-r044-analysis-b-luna，不让对方修改你树。manager可从引擎可信常量加入覆盖metadata，hook池明确排除。
5. 交真实aarch64-musl二进制SHA、input/config/pack SHA、RUN_PLAN/READY/契约、实际fake测试含earlyexit假PASS反例、≤25行报告、独立提交。原8 gate测试保留，Rust两腿tri回归；未闭合标BLOCKED，不伪造运行结果。

一级必修优先级覆盖较宽旧spec：先接第三方RH4663 WSS+HTTP，两者都只读gate。免费WSS不可用则在gate实现HTTP轮询→本地WS bridge；WS订阅/请求记账、push只统计。不得吞engine退出码。smoke必须elapsed≥850s、exit0、blocks>0、真实状态更新、blocked_methods=0、sampler summary存在；1s/exit1/blocks0反例必FAIL。CPU和summary无竞态，正式2h绑定实际PASS watchlist。其他字段增强尽力做，不能拖延核心可运行pack。不要因旧spec要求完整大改而超40min。
B新执行器CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-analysis-b-high，仅只读读取它；共享DATA_CONTRACT由你写、B读，不修改彼此分支。两腿方向若需要side-index，明确真实meta出处和zfo，不硬写方向。两腿和tri无decision时latency显式DEGENERATE。当前inputs路径沿用A外置包。只用现有共享cargo target，交叉编译脚本在tools/r044_zig_*，不要重复下载/创建target。
