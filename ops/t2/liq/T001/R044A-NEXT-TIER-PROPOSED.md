unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
本spec为下一档建议，尚未派发；只有一级重新分配准备预算后可启动。建议每档40min，启动时填实际deadline，不复用旧16:04:35Z。仅离线开发/fake测试/研究包，真实900s/7200s由根验收后启动。禁止真实交易、资金、钱包/私钥、live/run、RH_LIVE_ARMED、删除、reset、生产服务/节点配置更改。只改指定自有worktree；不碰18.191.158.48/Ohio~/rh。不自跑第三方RPC/真实feed。临时/构建/数据仅外置盘，共享cargo-target-liq。每个executor独立PID守护。
第三方免费RH RPC统一readonly gate，所有请求含batch元素≤10rps（滚动≤9留余量），429/quota锁存停止并notify，不换端点/付费/重试规避；所有方法只读，密钥只能文件/env引用且不打印URL凭据。无真实feed，本轮feed到达UNKNOWN。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
A建议档位gpt-6-luna medium第1次，base fc6779f7；原flash-high实际交付不可运行，详见R044-FINAL-PACK-REVIEW.json。新隔离worktree，不改旧A。
1. 第三方状态源必须完整：默认官方RH https://rpc.mainnet.chain.robinhood.com，启动查链4663；HTTP→本机WS bridge也受同gate预算和quota锁存，真实更新/gap/backfill/reorg清晰；禁止回落到Ohio本机节点状态。使用fake服务器端到端测试HTTP/WS。
2. 修900/7200 runner：外层timeout960/7260实际生效，保存engine退出码，cleanup trap仅终止本次子PID；真实900s/状态区块更新/gap/两腿tri启用/错误/禁方法/资源证据全面决定PASS。提前exit、0状态更新、forbidden、错误链、缺summary、429必须FAIL。长任务只交pack。
3. CPU/RSS每10s：引擎收到状态时刻而非dequeue/flush打单调时间戳，两腿tri均record decision ready；持续三次>80%先可靠写证据再停止仅自己engine、缩表最多2次新900s，保留三轮独立证据；2h绑定实际PASS watchlist SHA，不按文件存在猜选。sampler正常flush与监督cleanup不能竞态。
4. A/B冻结字段：两腿/tri完整token loop方向、V4 manager+poolId、state block、gas/net单位/旧tax freshness；历史tax未验证不能当当前真值。B旧tree只读wt-liq-r044-analysis-b-luna，不让对方修改你树。manager可从引擎可信常量加入覆盖metadata，hook池明确排除。
5. 交真实aarch64-musl二进制SHA、input/config/pack SHA、RUN_PLAN/READY/契约、实际fake测试含earlyexit假PASS反例、≤25行报告、独立提交。原8 gate测试保留，Rust两腿tri回归；未闭合标BLOCKED，不伪造运行结果。
