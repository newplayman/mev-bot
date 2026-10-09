# Base 研究线状态板

| 线 | 更新 UTC | 状态 | 进行中 | 阻塞/待批 |
|---|---|---|---|---|
| t2-base | 2026-10-08 | 立项，待 t2-base 启动 | — | 用户提供免费 RPC key（`~/.config/mev-research/base_rpc.env`） |
| t2-base | 2026-10-08T16:02:13Z | [DONE] T-000 接手对账完成 | 按用户指令等待 INBOX；T-001/T-002/T-003 已登记未启动 | 无待批；RPC 配置存在且权限 600，端点有效性待探测 |
| t2-base | 2026-10-08T16:04:00Z（指令时间） | T-001/T-002/T-003 已并行派发 | luna-medium：t001_entry / t002_rpc / t003_census，各独立工作树 | T-003 正式抓数依赖 T-001 地址核验；仅两个 Alchemy HTTP 值非空 |
| t2-base | 2026-10-08T16:24:59Z | T-001 首轮证据与 T-002 客户端已验收合并 | T-003 首轮收尾；Base 当前 factory 91/91 pair 与 1 笔真实清算 | OP 配置返回 Base chainId；历史覆盖与同块 USD 利润证据不足；T-002 跨日用量缺陷已修复 |
| t2-base | 2026-10-08T16:36:20Z | [ESCALATE] T-003 两次用量验收不通过；T-002 [DONE] | 三任务首轮成果均保留合并；等待一级裁决/INBOX | T-001 30 天统计、T-003 全历史/净利证据不足；OP 错链；Alchemy 281–299 请求 / 6,592–7,258 估算 CU，账户余量未知 |
| t2-base | 2026-10-08T16:40Z（一级裁决时间） | R-001/R-004 已落实；T-001 部分验收、旧 T-003 台账按现状关闭 | T-005/T-002b 执行；T-003b/T-003c 仅准备，API 抓数待客户端验收 | OP 等用户更正；不再返工旧记账、不计 luna 失败；历史改公共支持端点+Blockscout |
| t2-base | 2026-10-08T17:02:25Z | R-005 已落实，T-005 冻结功能收口 | 客户端提交后抽核关键测试，随即放行 T-003b/T-003c 真数据 | OP 等更正；工具够用即止，缺同块价格保持 unpriced |
| t2-base | 2026-10-08T17:09Z | [DONE] T-005/T-002b 验收合并；T-003b/c 真数据已放行 | 91 pair 历史与首版竞争者画像、同窗来源核验 | OP 等更正；Blockscout TLS EOF；未证明正净利，旧直连脚本禁止执行 |
| t2-base | 2026-10-08T17:17:38Z | 首版实证已合并，完整历史/净利仍证据不足 | T-003b 公共联合地址过滤已得 6 logs/2 tx，继续近30天分窗；同块定价小量核验 | T-003c EVENT_MATCH但完整双源不足；Blockscout TLS EOF；OP 等更正；报告删除违规已记录并恢复 |
| t2-base | 2026-10-08T17:45Z（本轮收口） | [DONE] R-001落实/T-005；[BLOCKED] 完整普查与净利 | 已合并341,000块/411logs/373tx/38pair与真实5-vault兑换；本轮网络停止，等INBOX | Tenderly传输失败/Base公共429/developer健康503/Blockscout TLS；OP更正、免费Blockscout key待用户；合规偏差已留痕 |
| t2-base | 2026-10-08T17:55:59Z | [DONE] R-002复核，T-002/T-002b已合并，无重复派发 | 固定UA的HTTP/REST/WS与既有补测证据已核实；无新增API请求 | OP按R-001等待更正；Blockscout/Flashblocks补测有失败证据，实际可达性仍不足 |
| t2-base | 2026-10-08T18:03:06Z | [DONE] R-003落实，T-005公共优先小修已验收合并 | 普通方法清单缺项仍先公共，失败才Alchemy；8定向mock及二级2抽测通过；补记原reason | 修复无网络；OP等更正；既有免费源故障与完整净利证据不足不变，等INBOX |
| t2-base | 2026-10-08T18:05:30Z | [DONE] R-004复核，首轮关闭与先T-005后T-003b已落实 | 统一RpcPool/台账、luna-medium；旧区间原样保留，无返工/升级/新网络 | T-003b完整历史与净利仍BLOCKED；断点52003937、免费源恢复/用户免费key与OP更正待决 |
| t2-base | 2026-10-08T18:12Z | R-005收口；R-006夜间三条三级已启动；R-007撤销OP等待 | luna-medium：OP/PT t005_pool、Morpho t004_morpho、UniswapX t003b_blockscout，各独立树；18:42Z首检查点 | 免费key统一NIGHT_APPROVALS；不返工旧账；截止2026-10-09T01:00Z，实际正净利仍证据不足 |
| t2-base | 2026-10-08T18:20Z | [DONE] OP路由/账本保护/订单GET验收合并，实际机会采样继续 | OP公共与兜底0xa，factory code4369bytes；T004单tx三清算待事实更正；T006无key官方GET真实采样已放行 | T004误传.jsonl覆盖旧事件，坏文件保留、新统一段启动；669旧基线与未知缺口披露；无已确认可达正净利 |
| t2-base | 2026-10-08T18:36Z | R-008已读派发：Blockscout免费key到位，历史主源切换 | luna-medium三条：t005_pool接PRO、t003b_blockscout回PT、t004_morpho清算；UniswapX PID81174有界采样继续 | 无新增待批；Morpho139USDC代理毛差非实际净利；OP同币报价负毛差；T004近端PID86637按R008保存停止，不再做采样工具返工 |
| t2-base | 2026-10-08T18:49Z | [DONE] R005时间盒/首段与夜间检查点落实；全历史仍BLOCKED | 两有界采样PID1193 Morpho/81174 UniswapX已核，最晚01Z停止；已合并PT批量样本与Morpho139USDC代理候选 | PRO三次TLS失败停止，credits unknown；真实可达正净利未证；旧账缺口留痕不重建，无新增待批 |
| t2-base | 2026-10-08T18:53Z | R006接续：三条luna-medium继续，不等待一级 | t004_morpho清算、t003b_blockscout订单、t005_pool小量DEX流动性核验；PID1193/81174沿用 | 目前无待批；PRO已授权但TLS失败，不重复；未证明可达正净利，01Z窗口与既定限额不变 |
| t2-base | 2026-10-08T19:12Z | R006夜间继续，R009 OP免费PRO恢复已派发 | 三条luna-medium：Morpho近端、UniswapX非独占筛查、OP地址历史；两单Fill已验收但首次观察晚12.18/2.03秒 | Base402不付费；暂无新增待批；未证明可达正净利 |
| t2-base | 2026-10-08T19:26Z | [DONE] OP单pair801tx分页及UniswapX第三Fill验收；夜间采样继续 | OP最终cursor null，3笔执行者样本；A4A2首观察早fill0.704s、后续缓存晚30.328s | OP receipt两次403，不重试；真实净利unknown，无新增待批 |
| t2-base | 2026-10-08T20:12Z | [DONE] R006阶段交付已合并；夜间采样继续 | PID1193累计19轮/1独立tx，PID81174累计217GET/727114bytes，均0连续失败；三级各自监控至停止边界 | OP801tx、UX5例均pre-decay，未证真实正净利；暂无待批，最晚01Z |
| t2-base | 2026-10-08T20:13Z | [DONE] R007再次确认：OP解除阻塞、并入T003b与Base并行 | 公共/兜底已验0xa，OP74pairs/单pair801tx；luna-medium t005_pool补费用资产流，另两条Base采样继续 | RPC公共优先、Alchemy最后兜底；不等变量，无新增待批 |
| t2-base | 2026-10-08T20:18Z | [DONE] R007 OP并行已落实，历史费用/资金流样本验收 | dfafddbe安全接口+2mock PASS；一笔sender WETH奖励减API报告fee按1:1正差740460779201wei ETH-equivalent | 当前可达/完整native净利未证；公共RPC优先、Alchemy仅兜底，暂无新增待批 |
| t2-base | 2026-10-08T20:18Z | [DONE] R008 key已实际启用，按R009适用OP免费覆盖 | OP801tx/交易费用资金流已取；三级补其他pair，Base Morphohistory保留公共池，PRO共享余额最近99240 | Base402不付费；80%降速，无新增待批 |
| t2-base | 2026-10-08T20:25Z | [DONE] R008免费PRO用于T003b/T004 OP历史，续采已验收 | factory74pairs；两WETH/OP活跃页；Morpho四页200logs/97tx无Liquidate；2mock PASS | 第二费用正差样本native续页500留缺口，不称全净利；Base402公共池继续，无新增待批 |
| t2-base | 2026-10-08T20:25Z | R009已读执行，新增R010核心净利/保本余量三条并行 | luna-medium：Base公共大跨度 t003b_blockscout、OP801 t005_pool、TPDA公式 t004_morpho；两个既有sampler不重启 | 01Z首版；Base402不付费，大跨度尚待真实验证，未知不当盈利 |
| t2-base | 2026-10-08T20:33Z | [BLOCKED] R009 Base大跨度本轮无成功响应，已停重复probe | 四端点10k日志或health失败，100k未测；原341k/411logs/373tx保留；OP801费用采样、Base字段恢复并行 | 不使用BasePRO/付费/Alchemy十块扫；source阻塞不判路线证伪，01Z首版 |
| t2-base | 2026-10-08T20:38Z | R010已有数据恢复继续：Base373曲线匹配，OP首50详情成功 | Base20immutable getter/23begin；OP50仅分层样本、49curve匹配/34sender与eventdiff一致，全801采集继续 | R009大跨度source缺口不变；净利/可达与固定lot阈值分开，无付费/新增待批 |
| t2-base | 2026-10-08T20:42Z | [DONE] R010首版OP50/Base373曲线已核合并，全801继续 | OP34严格subset同币费后中位0.000459982 WETH；49条件BE中位2183s；920bb45f两边界mock PASS | 仅条件lot阈值，历史余额/净USD/native仍未知；R009 Base大跨度源缺口未解 |
| t2-base | 2026-10-08T21:07Z | [DONE] R010首版收紧统计并核历史cap单点；R011已派发 | OP34费后代理中位0.000460 WETH/33条件余量中位2310s；Base30条件毛余量41s，一receipt代理正差 | OP801继续；Base最近30天公共池阶梯，原lot早两块不可达但较小lot毛正；净USD/总体可达仍未知 |
| t2-base | 2026-10-08T21:10Z | [BLOCKED] R011四公共端点500块首阶未成功，近30天补采未启动 | public429/publicnode403/developer503/Tenderly chainId失败；15begin含health；341k旧覆盖复用，估算缺955k | 未测1000/2000/5000或91地址，不推跨度上限；官方subgraph覆盖/免费key待核，OP801继续253/801 |
| t2-base | 2026-10-08T21:12Z | [BLOCKED] R011来源缺口已核交付，免费Graph key攒NIGHT待批 | d38ec06c/bd0eac84已合并；官方Base子图代码有映射，线上覆盖/ABI兼容未证 | 不注册/不查新源/不付费；OP801及原采样继续，已知341k覆盖不当完整30天 |
| t2-base | 2026-10-08T21:12Z | R012已读：T007最高优先，三条luna medium并行 | OP74pair30天覆盖/三档X静态反事实/官方flash路径成本；复用既有801与factory | 01Z首版，条件38min不当完整可达窗口；Base不深挖，只收敛饱和度判定 |
| t2-base | 2026-10-08T21:19Z | R012/T007中间首版已核合并，74pair覆盖继续最高优先 | 同币120近期事件三档X毛阈值均不足；零费诊断0，非全OP判定；2测试PASS；helper gas/route未知 | 建议有限只读影子验证；Base饱和迹象停止深挖，整体证据不足；01Z前继续完善74pair覆盖 |
| t2-base | 2026-10-08T21:35Z | R012/T007首版含异币2实证与flash兼容限制，74pair覆盖继续 | 两笔direct WETH−已知费proxy 3.51e-7/4.58e-9，均低X；实际ABI custom6参/未verified，不外推官方helper gas | R011 Graph key当夜延后，无新增待批；Base判定已交停止深挖；801与T007共享.1RPS未提速 |
| t2-base | 2026-10-08T22:01Z | [DONE] R012/T007首版三门槛表已核合并，Base判定已交 | OP74源分页收口/1190event/1175tx；129同币三档gross0，4异币proxy低X；root去重/游标2测试PASS | 全OP日净利与官方helper gas/可达库存未知，当前不支持正式影子；原801及sampler依原bounds继续，无新增待批 |
| t2-base | 2026-10-08T22:05Z | [DONE] R013全部Base采样停止；资源全转OP | 341k块饱和迹象/总体证据不足；PID1193及81174退出二级已核；OP离线shadow准备合并 | R014已派：全历史/近期同口径月度对账与前10异币历史报价；原801继续，01Z前交结论 |
| t2-base | 2026-10-08T22:11Z | R014对账已验收合并，前10异币历史估值在做 | 同e288旧681/近期120毛中位.000450693/.000000998，约451倍压缩；月度n与fee代理局限已报 | 931观测成交top10；核vault份额→underlying历史兑换再报价，未知不填0，01Z前路线结论 |
| t2-base | 2026-10-08T23:04Z | [DONE] R014首版已核：停止扩展当前OP三档被测路线，总体证据不足 | 月序列/全801已齐：全史550 strict中位.000459851、近期67中位.000005466且三档0；前10异币7pair×3净代理全低X，10代表现金流全低X | 3资产quote未知/前置cap与完整helper未证，不强判全OP饱和；OP新增取数停止，Base不补采，无新增待批 |
| t2-base | 2026-10-08T23:09Z | R015已读：PT证伪（近期）停止投入；三级全力Morpho Base+OP | Base公共Morpho过滤500/1000/2000/5000实际成功；OP新freeze尾页50条与旧页11重叠，继续历史分页；139USDC seed跨线/净额在核 | 01Z进度、06Z首版；OP600PRO/Base2000begin/核心200begin，免费池与共享台账、只读守卫 |
| t2-base | 2026-10-08T23:22Z | [DONE] R015进度已交，Morpho完整首版继续 | Base1tx/3仓，2小仓前一块健康→成交块清算；139USDC仅整批代理，12前态核算PASS；OP64新页运行中 | 30天覆盖未全，近端有限扩采；01Z已提前交、06Z完整首版，PT停止投入 |
| t2-base | 2026-10-08T23:38Z | R015进度更新：Base2tx/4仓，OP分页继续 | 新WETH/WETH N−2健康/N−1不健康/N清算，未见多块拖延；条件proxy.000412WETH但异常oracle/库存未证 | 10,294块Base覆盖；head伪造守卫已修，USDC单位错已核正；整体证据不足，06Z前收口 |
| t2-base | 2026-10-09T00:10Z | [DONE] R015完整首版提前交：Morpho证据不足，PT证伪近期停投入 | Base4仓/2tx/10,294块；OP30天来源16,217键Liquidate0，indexed head未证；无已证多块拖延/严格净利未知 | 323PRO begin含1未收尾/322页，采集已退出；无正式shadow、新付费或新增待批，REPORT-R015 |
| t2-base | 2026-10-09T00:13Z | R016已读并开工：官方免费Morpho GraphQL替代Base扫描 | 三条luna medium：API schema/adapter、90d全取分30d、10tx链上抽核+分桶；OP只核规模不追历史 | 06Z首版，400共享POST/.2RPS/200MB，80RPC/10tx；不以现价冒充历史价，缺延迟留二版 |
| t2-base | 2026-10-09T00:23Z | R016官方API90天采集及审计已交，10tx抽核继续 | 3224事件/1841tx/78市场；30d2384，event top5 43.54%；26API begin全成功，2.79MB正式raw | API分页非全链独立完备，历史净利/延迟待证；≤5POST当前价仅作规模代理，OP停止追采 |
| t2-base | 2026-10-09T00:30Z | [DONE] R016首版已验收交付：Morpho证据不足 | Base90d3224/1841tx、30d2384/1249；10tx12event全符；偿还额现价<$100 n1787，历史净利/延迟unknown | 28API成功+20公共抽核begin含2恢复error，Alchemy0；OP停止追采，延迟留二版，REPORT-R016 |
| t2-base | 2026-10-09T00:41Z | R017已读并三线开工：小额Morpho是否进入shadow准备 | 4桶各20独立tx费用/DEX、共用小额30仓跨线、历史奖励/分桶竞争 | 06Z；公共优先Alchemy末兜底，2384是event非tx；净利>0且延迟median≥2须有证据，未知不0 |
| t2-base | 2026-10-09T00:53Z | R017进度：历史毛奖励/分桶竞争完成，80receipt齐 | <$100 historicalgross median$2.00；100–1k$38.66；price有效2108/2384，unknown276；30delay与成本对齐 | BaseV3历史quote已成功代表点；长尾无池/回退与历史state一致性换源继续；06Z首判shadow |
| t2-base | 2026-10-09T01:21Z | R017延迟已收口：小额shadow门槛未达，成本报价在途 | 30仓19个N−1健康，median block-end上界1块(2s)<要求2块；两桶分别12/20、7/10健康 | 不进入shadow，未泛化全Morpho；80receipt齐，210batch报价自然收尾，停止扩新route；06Z完整报告 |

| 2026-10-09T01:46Z | t2-base | [DONE] R017有限证据收口 | 小额30笔延迟中位上界1块<2块，不进shadow；80收据费用齐/DEX净利1可估79未知，未落盘批次预算停；REPORT-R017.md，等待INBOX |

| 2026-10-09T02:08Z | t2-base | R018并行开工 | T008特殊市场分层 + T009当前不健康仓位；复用数据/逐响应落盘，08Z首版；通用小额与旧对象保持停止 |

| 2026-10-09T02:36Z | t2-base | [ESCALATE] R018首版提前交付 | 市场78/低地址52/近期26，当前183仓37市场；未证联合机会，不进shadow。cap子项二次错误撤回，净额/日均unknown；175begin/0pending采集停，REPORT-R018.md，等待裁决 |

| 2026-10-09T02:52Z | t2-base | R019唯一T010开工 | PT/RLP state override清算+兑现有限验证；1条luna-medium，其余Morpho停止，06Z从简交付 |

| 2026-10-09T03:09Z | t2-base | [DONE] R019/T010首版 | PT/RLP合约清算数额返回成功；PT被测退出减偿还未扣gas−7.370741USDC，RLP净利unknown；96/150begin含16错误样本，0pending，全部停，等待INBOX |

| 2026-10-09T03:13Z | t2-base | [DONE] CLOSEOUT / R020 | CLOSEOUT_20261009_CN.md已交；12已验收分支合入主线，本线采集进程0；研究线停止，不开新任务 |
