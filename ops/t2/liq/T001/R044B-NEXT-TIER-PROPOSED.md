unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
本spec为下一档建议，尚未派发；只有一级重新分配准备预算后可启动。建议每档40min，启动时填实际deadline，不复用旧16:04:35Z。仅离线开发/fake测试/研究包，真实900s/7200s由根验收后启动。禁止真实交易、资金、钱包/私钥、live/run、RH_LIVE_ARMED、删除、reset、生产服务/节点配置更改。只改指定自有worktree；不碰18.191.158.48/Ohio~/rh。不自跑第三方RPC/真实feed。临时/构建/数据仅外置盘，共享cargo-target-liq。每个executor独立PID守护。
第三方免费RH RPC统一readonly gate，所有请求含batch元素≤10rps（滚动≤9留余量），429/quota锁存停止并notify，不换端点/付费/重试规避；所有方法只读，密钥只能文件/env引用且不打印URL凭据。无真实feed，本轮feed到达UNKNOWN。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
B建议档位gpt-6-luna high第1次，base f37e2f0；原medium一次返修后19 tests通过但完整分析必需实现缺失，报告自承DIAGNOSTIC_ONLY。新隔离worktree，不改旧B/A。
1. 保留direct/module CLI、coverage raw SHA/from-to/header/receipt/null/exclusion验证；冻A实际1080输入而非9679旧census宇宙，V4 manager应来源可信引擎常量+poolId，缺证仍UNKNOWN。采集只根启动经A localhost统一gate，不自行网络长跑。
2. 建真实receipt Transfer+Swap+成功状态的逐账户/token Decimal净流，方向/闭环不等于套利盈利；记flashloan本金/fee/native gas/L1fee/外部转移/税，不能重复扣手续费。混合asset保留向量，只有同块有据价格才能折USD；信息不足UNKNOWN，不填0伪造实际净利。
3. 逐decision N..N+3真实同向loop匹配；反向不匹配，hook/missing state out-of-scope；无人执行不等于FP。reverse census独立在同完整观测universe，数据不足不提供全链漏报率。A字段缺口保留UNKNOWN并给最小side-index字段contract，不改A。
4. N+1模型只用到达之前因果状态/费用做可达区间，blockend不能证明blockmid；对手净利不充当我方下界。报告可判定/UNKNOWN/out-of-scope分子分母、有效时长、小n DEGENERATE。未有真实运行数据一律PENDING。
5. 交根拿到A raw后可执行的CLI/RUN_PLAN+CSV/JSON schema+真实raw receipt fixtures E2E，保留19原测试并新增正/负净流、flashloan、普通router流、缺费/价格UNKNOWN、错误方向、N+1未来信息反例。只承诺实做指标，≤25行报告+commit及实际命令输出；high仍失败交一级不再升级。
