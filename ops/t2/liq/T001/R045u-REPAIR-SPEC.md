unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级 agy flash-medium，40min，Mac 本树离线直接执行；不得再委派、调用 MCP/Gemini/其他 agent；不读取 env/secret。R044G 高优先，R045u 为常设下一项，不是第三次复审 T。
新类别理由：T 确认真实 872 Exchange 签名事件/333 tx（315 共现已列 Swap），但没部署 ABI。U 不猜 Exchange 字段或官方协议，独立盘点该 emitter 参与的完整 Transfer 资产流及方向，筛出需要 primary 证据的真实对象。
硬线：0 网络/RPC/SSH/browse/feed/钱包/签名/资金/私钥/key3；不碰节点或路由，不改 engine/其他任务，不下载安装删除/reset/forcepush。临时/缓存只外置 out/tmp。
输入固定 out/r045t/data/groups.json/summary/catalogue_source_sha 与 out/r045s/data 清单，P3 双 rpc_cache.jsonl/registry（路径在 T summary），先验证 SHA。emitter=0x8f10b468b06c6fd214b65f87778827f7d113f996，topic=0xa6fee24309b1d83d9ec7b9e4dbb73c6f882746efbfb26db7b7d9e9f2fb6dc95a。仅本地签名，indexed/字段语义 UNKNOWN，不得解码其 data 成声称的金额或资产。
生产流水线从两个完整 receipt caches 读成功交易，逐日志严格 receipt txHash/blockHash/blockNumber/transactionIndex/logIndex 与 payload 绑定，same tx 冲突先隔离（包括 failed/unknown/malformed 变体），getLogs 不能补 receipt。选 emitter+topic 真事件 tx，独立复算 333/872，不能照抄 T 数。
逐 tx 解码 canonical Transfer(address,address,uint256)，严格 topic 数、地址 padding、data word、removed 与身份；仅统计日志可见资产净变化，针对该 emitter 和 tx.to 分开记，不把 tx.to 自动认套利执行者。amount 原始整数/按 token 地址隔离，未知 decimals 不缩放，native/税/rebase/余额/内部原生转账/trace 缺证 UNKNOWN；gasUsed*effectiveGasPrice 原生单列，不能从 token 原始额直接扣 gas，不给 USD/利润。
分类 observed inbound-only/outbound-only/both/netzero/no-Transfer/UNKNOWN；这些不是交易意图。列 emitter 对手地址、token 与已列 pool 重合（registry 仅候选绑定）及同 tx swap 共现；分母唯一 tx 去重。sample n<3 DEGENERATE，不作策略结论。至少3不同 tx raw 完整 Transfer 与独立 receipt 全量净额可根复算，不能只挑有利 log。CSV 每 tx/token/address 原始入出净；summary 来源/产物 SHA。
测试必须实际 production entry 合成正常3tx正例、多 token、self transfer、zero net、错 padding/坏 identity、同 tx success/failed/冲突 logs、malformed 变体污染、getLogs不能补，明确 synthetic 非真实。真实全量重跑命令输出。交 tools/r045u_exchange_flow_census.py/tests/test_r045u_exchange_flow_census.py/out/r045u/data/ 和 ops/t2/liq/REPORT-R045u.md≤25行，仅 owned files commit，不改 T/S/code；40min 到时冻结交付退出，PID守护通知根。不联系一级不派后续。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

根首验7bad39b6，6PASS0.03s，未合；一次原flash-medium原预算小返修，deadline仍06:04:56Z，不升级不第三审。
B1 已实测生产反例 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045u-root-review/counterexample.json：合法入账Transfer+坏padding出账Transfer被静默丢掉，3tx误判inbound-only。任何 canonical Transfer topic但坏shape/padding/data/identity 应整tx流量UNKNOWN或隔离，不可给完整netzero/单边流。加真实run_census生产反例，包含noTransfer/单边/netzero所有误阳性；坏数据不能当0，也别用getLogs补。
B2 receipt变体比较只比较logs，缺header/to/gas等。空logs同tx异block/不同to、同logs不同gas应隔离或字段UNKNOWN，不能first-wins。合法success+failed/unknown/malformed及sameidentity不同payload必须整tx隔离；新增生产测试证明。
B3 原summary SHA重跑不一致，仅candidate_binding_pools受set遍历截前20影响；sorted后确定截取，根重复启动两次全产物应字节同。默认r045t_expected硬编码333/872改为从冻结T目标group动态读取（合成fixture另提供明确基准）。原verify_fixed_inputs missingfile/expected可跳过，不得宣称SHA闸完备：真实模式必要固定inputs/pins缺失就报错；synthetic模式允许显式独立manifest。
B4 report写3笔各+1 wei错：token raw最小单位不能叫native wei，无decimals/价格就写每token +1 raw单位；分类仅日志非余额/盈利。 gas0价不得用or回退成别值，缺gas/缺有效price/坏tx.to写UNKNOWN。
交最终code/test/真实全量重跑/pins/stdout/report≤25行；只ownedfiles明确commit，退出guard通知根，不网络不重派。
