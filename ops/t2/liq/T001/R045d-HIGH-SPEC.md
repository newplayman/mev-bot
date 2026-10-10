unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-high，阶梯v2第二档，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
安全：禁止真钱、签名、发送、钱包/私钥/secret/env读取、key3/任何Alchemy、Ohio/节点SSH、~/rh、feed/WSS连接、生产启停、删除/reset/forcepush；不用付费服务。R044任何文件/运行包/配额不碰。
数据优先离线P3：只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/remote_census、analysis/fleet_revenue_20261004、analysis/fleet_tactics_20261004、analysis/window_*、/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T*；先小范围rg找manifest/schema，禁止遍历cargo-target/tmp大树。不要写入源语料。链RH=4663，非Base/Arbitrum。继承旧结果须核原始数据，缺项列出。
如必要小额补只读RPC，仅用tools/onchain_research/rh_rpc_pool.json中分配alias的enabled免鉴权公共端点；不读取其他endpoint/token字段，不加载任何ENV文件。请求先核chainId4663，方法仅eth_chainId/eth_blockNumber/eth_getLogs/eth_getBlockByNumber/eth_getTransactionByHash/eth_getTransactionReceipt/eth_call；统一≤0.5rps、总≤1500元素（批量逐元素计），持久计数请求前+1，timeout≤15s，429/额度错误立即停止本轮RPC，不重试/轮换。无公开端点就离线继续。记录脱敏method/count/errors。网络采集不准后台长跑。
输出/缓存/TMPDIR只能外置盘本任务out；原始inputs不可变、冻结SHA256/时间/覆盖区间与gaps，合成测试与真实研究严格分开。提交真实可复跑分析脚本、最少有意义正负测试、CSV/JSON明细/summary/manifest、commands.txt实际输出和≤30行报告REPORT-R045d.md。只交计划是失败。结论三档=推进/低成本待命/放弃；净利与所需基础设施成本同时间尺度比较，未知不作0，无足够覆盖不能放弃，推进需可达净利实证。读ops/t2/gen/REPORT-T016-G015-POLICY.md口径（如存在）。抽样至少3原始案例（少于3全列），报告引用txhash/block/log索引证据。结果未知也交可复跑脚本/缺证表，不伪造。
执行完只git add本任务文件并commit，输出commit/SHA/status/实际测试结果，退出让根验收；不得自己启动下一项或长期监督。


任务R045d：四跳回补的真实环路与净现金流归因（P3离线，不发任何RPC）。
承接已验收C2ea49ba6/根803393f5：17对sqrt-price回归关联、16去重back tx、15from，数据 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045c-high/data/small-repair/backrun_pairs.csv 和 manifest.json。禁止覆盖这些文件。当前金额基于符号decimals/锚价假设，不是验证USD，net/可达性UNKNOWN。
用户持续授权完成一项立即下一项，理由：gen已有G023在做全链2/3/4/5+腿数普查，本题只对C真实回补集合做逐tx机制与净流，以验证有没有真实四跳回补/慢速可达边界，避免重复全链统计。48/69或34旧错误数不得继承。
目标：从完整原receipt解码所有V2/V3/V4 Swap，建立真实方向token_in→token_out，用P3注册信息/Initialize日志/既存pool/token metadata确认地址，不从symbol猜方向；区分同一首尾token闭合的简单环路、分叉/混合路由、重复池/同池multiple swaps；“≥4条Swap”不等于四跳环路，只有连续4edges token闭合才称四跳，列2/3/4/5+和UNKNOWN。
对16back tx（关联同一tx只算一次）逐条归因：block/idx/logs/token/pool/EOA+执行合约分账户ERC20净流，本金/flashloan进出不能当毛利；native缺trace UNKNOWN；gas真实receipt nativefee；USD仅同块价格证据，缺则UNKNOWN。说明这些是价格回归后的路由，不自动等于JIT/获利。C前态采用完整覆盖闸门，N+1可达性只能按受限观测给边界不能用交易序推接收毫秒。不重做C阈值，不全链年化。
交付REPORT-R045d.md≤30行三档，routes.csv/json、netflows.csv、manifestSHA/source时间/gap、脚本+production正负测试、commands实际输出/3原始案例。无证据也交有效UNKNOWN表，不假闭环、不硬USD、不误把未知当0。测试至少非闭环4swap、同一tx两条2腿不能当4腿、真实direction闭合4腿、缺tokenmappingUNKNOWN、principal/flashloan零净流、重复关联不重复利润、native缺traceUNKNOWN。仅本任务文件commit，不能改其他分支，不spawn/不删除，不运行Ohio，不加载keys/Alchemy/feed。执行完退出待根，不开下一项。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。



根验收打回f7848814，证据 ops/t2/liq/T001/R045d-ROOT-REJECTION.json（复制给本树）。medium真实失败1，当前flash-high仅1次45min新绝对预算；非几行小修，因为方向错误改变主要结论。
B1 V4符号：V4 BalanceDelta负数是用户支付input、正数是用户收到output，V3相反；现代码把V4按V3处理。官方https://github.com/Uniswap/v4-core/blob/main/src/PoolManager.sol 的swap/_swap与https://github.com/Uniswap/v4-core/blob/main/src/libraries/Pool.sol、interfaces/IPoolManager.sol可作为来源（已有根核，允许只读已列官方raw文件少量获取冻结，不发RPC）。构造(-100,+99)完整6words V4 Swap的生产decoder必须token0->token1、input100/output99；(+99,-100)必须相反，不能只测手造已decoded edges。实际可信RH PoolManager=0x8366a39cc670b4001a1121b8f6a443a643e40951，其余发射者同topic不能当V4。
B2 根只纠正V4方向、保留你原permutation classifier，在16笔中看到图四跳2笔（57fa7d81与f6a4e9f7），与原0结论相反。不要硬接受根2或原0：全量再算。按logIndex顺序完整列edges；分别报告“图闭环（允许重排）”与“真实日志顺序连续闭环（禁止任意permutation冒充连续）”。flashswap嵌套可导致日志顺序不按经济路径，缺call trace就执行顺序机制UNKNOWN，不因图闭环断言真实连续执行/可达套利。原classify_route把[A->B,C->D,B->C,D->A]排列成环再称连续，是假措辞；加反例测试生产classifier，图闭环可以true但ordered不能true。两条2腿与4腿区分不变，局部与整tx覆盖分开。不能仅因swap未按经济排序就称分叉/无套利。
B3 合约USDG净Transfer原始整数205726不是205726 USDG、更不是利润。无已验证decimals只写raw_units、token地址与metadata证据；若已验证decimals可用Decimal精确换算，symbol仅标签，缺pricing/trace/资本变动就netUSD/native收益UNKNOWN。报告删除“合约获利205,726 USDG”和“严格剔除本金”无证断言；全部Transfer账户净流自动对消principal仅是net-flow accounting，不识别每一笔借款/本金语义。别把EOA+合约内部移转双算。
B4 要严格ABI长度/topics/已失败receipt排除/重复log排除与冲突UNKNOWN；V4完整6words与topics3，V3完整5words/topics3，V2完整4words/topics3。新增production正负测试：两方向V4真实ABI、V3符号保持、错manager、不完整事件、失败receipt、重复receipt/log、冲突source、raw_units非human单位、缺decimals/trace/pricing保持UNKNOWN。排序由logIndex确定，候选位置/block/idx均核receipt。
B5 不覆盖旧real/data或根拒绝证据；本轮out只 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045d-high/data ，tests E2E也必须改用该out或本任务TMPDIR，不往旧R045d-real写。不删除原REPORT-R045d.md，保留为历史打回，最新统一ops/t2/liq/REPORT-R045d.md，新报告动态生成各数字与样例，不能手写固定0/2/6/8。
B6 报告≤30行给图vsordered/UNKNOWN、各类n/分母、3真实原始案例、实际gas/net rawunits、来源SHA/coverage边界。原C集合16交易只是受限关联，不是连续全链普查；字段缺失给UNKNOWN，不把失败/部分解析称100%完整。5+类别不能因字符串5_hop/6_hop遗漏。结论三档与DEGENERATE分离，不把DEGENERATE当第四档经济结论。硬件/生产成本未知不当0USD/day证明。测试/命令真实输出与git commit/status，禁止仅计划。
