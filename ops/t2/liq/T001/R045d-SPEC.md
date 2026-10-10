unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。一级 R045 用户授权只读研究；R044 最高优先级不变。
模型 gemini-3.8-flash-medium，阶梯v2第一档，本轮45分钟绝对截止；仅在本工作树修改本任务脚本/测试/报告，禁止改其他工作树/分支。不要自行升级模型。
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

