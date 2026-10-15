# RH 慢速桶：我方冻结合约 ArbExecutorV3 可达性仿真（2026-10-15，t1 子代理，只读）

**结论（全部由下列数据算出）**：在 495 笔优先集中，我方合约在"比竞品早 1 块出手"前提下可达的净利约 **$34/天**（95% bootstrap $1–$97；n=130 随机样本，其中单笔 $8.04 占净利和的 87%，可执行事件净利中位数 $0.18），相当于普查口径 $3,134/天的 1.1%；Top20（普查 $1,798，占 57%）可执行 0/20。可执行比例 9/130=6.9%（Wilson 95% 3.7%–12.6%）。结构性阻断：101/130（77.7%，占随机样本普查美元 88%）的竞品路由不是代币闭环，无法用 executeArbN 复现。结论偏负：不足以单独支撑慢速线上线。

## 0. 方法与可信度基线（均为真实 RPC，无 mock）
- 节点：d3-111-claude 本机 127.0.0.1:8547，chainId 0x1237；仅用白名单方法（eth_call/debug_traceCall/debug_traceTransaction/eth_estimateGas/receipt/block/blockNumber/chainId），无任何签名/发送。请求 1144 条（+6 条重放校验）≤3000，间隔 ≥0.21s（≤4.8 rps）。每条记录 method/请求原文/响应 SHA256/字节数：`$R/requests.jsonl`，响应原文 `$R/resp/NNNNN.json`（$R=`/data2/t1-slow-capture-sim-20261015T093612Z`）。
- 合约核验：runtime.bin（sha256 adc63869…）= solc 0.8.26 `--via-ir --optimize`(runs=200) 编译结果，仅 5 处 immutable 引用（95 字节）不同；poolManager immutable=0x8366a39c…0951（来自 runtime，非阻断）。存储布局（solc --storage-layout）：owner=slot0，pendingOwner=slot1 偏移0，paused=slot1 偏移20，locked=slot2。**偏差**：任务写 locked=0，但 nonReentrant 要求 locked==1（构造值），故 override 为 slot0=owner、slot1=0、slot2=1；冒烟用空计划 from=owner 得真实回滚 BAD_LEG_COUNT，from=0xdEaD 得 ONLY_OWNER。stateOverride 仅覆盖目标空地址的 code+3 个 slot，未覆盖任何余额/nonce。
- 路由还原：receipt + debug_traceTransaction(callTracer, withLog) 逐个提取 V2(0x022c0d9f)/V3(0x128acb08)/V4(PM swap 0xf3cd914c) 调用（剪除已回滚子树，代理 DELEGATECALL 去重），池 token0/1 与 V2 储备用 eth_call@N-1；swap 数与 receipt Swap 日志数逐笔一致（成功解析的 145/145；另 5 笔 ABI 解码异常记 UNK）。V2 fee 由竞品自身成交反推（仿真用到的 2 个 V2 池均为 30.000bps）。
- 可执行判定顺序：存在 ≥2 腿且金额连续（下一腿输入/上一腿输出 ∈[0.5,2]）的代币闭环 → 否则 NC；闭环含非 0x08E5…A080 hook → HOOK；基准币非 WETH/ETH → NWQ；其余 EXEC。ETH/WETH 边界按合约规则归一（address(0) 表示原生）。
- 仿真：debug_traceCall(minProfit=0) 读 ArbExecutedN 事件得毛利；再用 eth_call 在 minProfit=P 成功、P+1 回滚 INSUFFICIENT_PROFIT 双向确认；种子 amountIn=竞品首腿输入 ×{0.5,1,2}，且 ≤Morpho@该块真实余额；eth_estimateGas(带 override)；floor=ceil(1.3×gas×3×baseFee(该块头))+2e13 wei。USD 价：WETH/USDG V3 池 0x52e65B17…71Ca slot0@同块（$2,316–$2,500，波动 8%，普查用 $2,429）。
- 种子：Top20 按 usd + 随机 30（random.Random(20261015).sample，源为 tx 排序后的余下 475）。**超出任务的加项**：再对余下 445 笔同种子随机抽 EXT100（+约 450 请求），与 RAND30 合并为 130 个简单随机样本用于外推；RAND30 单独标 DEGENERATE（可执行仅 1）。

## 1. 主样本 50 条（T=Top20, R=随机30；NC=无闭环/金额不连续；HOOK=闭环但含未建模 hook；毛/floor/净 单位 wei(WETH)）
tx前10|N|组|竞品usd|协议|类|N-1 结果|N-2 结果
0x63e4058e|88663859|T|295.3|V4/V4|NC|-|-
0x7b254cb6|88425956|T|171.6|V2/V2|NC|-|-
0x1945b3c1|88902068|T|170.8|V4/V3|NC|-|-
0x59883071|88420518|T|149.9|V4/V4|NC|-|-
0xe440c319|88091768|T|121.5|V2/V2|NC|-|-
0x170ddad0|88590052|T|109.2|V3/V3P|NC|-|-
0xcdf6ae9f|88398896|T|101.2|V3/V3/V3|NC|-|-
0x66a57417|88428308|T|86.8|V3/V3/V3|NC|-|-
0xa1d6a79d|88919624|T|72.2|V3/V4|HOOK|回滚:UNMODELED_HOOK(trace)|未测(N-1已拒)
0x8286c1f8|88922896|T|63.1|V3/V4|HOOK|回滚:UNMODELED_HOOK(trace)|未测(N-1已拒)
0x166300fa|88810442|T|53.8|V3/V3/V3|NC|-|-
0x7ba103c8|88545688|T|51.1|V4/V4/V4|NC|-|-
0xa1c218fd|88411093|T|48.9|V3/V3|NC|-|-
0xa3388187|88539812|T|47.1|V4/V3|NC|-|-
0xc18e770d|88603724|T|44.6|V4/V4|NC|-|-
0x2adf1905|88866900|T|44.3|V4/V4|NC|-|-
0xe48ca828|88546811|T|43.7|V4/V4/V4|NC|-|-
0xa3311b95|88283298|T|42.7|V4/V4|NC|-|-
0xaa3ac7fa|88427539|T|40.3|V4/V4|NC|-|-
0xa311405d|88895427|T|40.0|V4/V4|NC|-|-
0xfdd82e12|88345378|R|0.2|V3/V4/V4/V3|NC|-|-
0x36221cc0|88928472|R|0.2|V3/V2/V3P/V3|NC|-|-
0x33d16839|88691157|R|2.6|V4/V3|NC|-|-
0x70e84845|88866848|R|0.4|V3/V4/V4|EXEC|毛152848534652074/floor134912997758000/净+17935536894074|毛152848534652074/floor132228214202000/净+20620320450074
0x7cd33241|88880919|R|0.3|V3/V3|NC|-|-
0x01549cb6|88491156|R|4.0|V4/V4|NC|-|-
0xdb0e148f|88551069|R|0.9|V4/V4/V4/V4|NC|-|-
0xdba80f1f|88663508|R|28.5|V4/V4|NC|-|-
0x07cb8193|88779502|R|4.2|V3/V3|NC|-|-
0x052e0a3a|88790105|R|1.5|V3/V3/V3/V3|NC|-|-
0xa53ed45f|88141691|R|0.5|V4/V4|NC|-|-
0x323fd2c7|88541044|R|0.4|V4/V4|NC|-|-
0x88b53631|88499887|R|0.3|V3/V3/V3|NC|-|-
0xdd06010d|88864669|R|0.5|V4/V4|NC|-|-
0x6dd35913|88328452|R|0.2|V4/V4/V4|HOOK|回滚:UNMODELED_HOOK(trace)|未测(N-1已拒)
0xf44465ea|88342387|R|1.2|V3/V3/V3/V3|NC|-|-
0x63b86d05|88716747|R|0.2|V4/V4|NC|-|-
0x9b7c48fb|88406098|R|0.2|V4/V3|NC|-|-
0xb1160227|88813831|R|0.4|V3/V3/V3|NC|-|-
0xbc2c7b16|88119345|R|0.2|V3/V4|NC|-|-
0xd4ab3e09|88087073|R|0.8|V3/V4/V4|HOOK|回滚:UNMODELED_HOOK(trace)|未测(N-1已拒)
0xad579074|88176511|R|1.5|V3/V3/V3/V3|NC|-|-
0xf7455317|88517406|R|3.4|V4/V3|NC|-|-
0x633eeb0a|88737021|R|1.8|V4/V4|NC|-|-
0xdd5cc2f3|88537634|R|3.1|V4/V3/V4|NC|-|-
0x39f47e92|88801762|R|0.2|V4/V4/V4|NC|-|-
0xd30de5a9|88758557|R|0.3|V4/V4/V4|HOOK|回滚:UNMODELED_HOOK(trace)|未测(N-1已拒)
0x7f5dbfbf|88368031|R|0.6|V3P/V4|HOOK|回滚:UNMODELED_HOOK(trace)|未测(N-1已拒)
0xbbc7fbcf|88368989|R|0.4|V4/V4|NC|-|-
0xe4abea38|88264492|R|1.3|V3/V3/V3/V3|NC|-|-
- 0x70e84845 复核：N-1 毛 152848534652074 wei = 竞品该 tx 机器人实收 net ETH 152848534652074 wei（逐 wei 一致）；NC 行的 revert 原因不适用（未构造计划，不调用合约）。HOOK 行真实回滚证据：trace seq 799（0xa1d6a79d，hook 0xC15b…6080）。

## 2. EXT100 中进入仿真的 19 条（其余 81 条：NC 76 / UNK 5；N-1 与 N-2 列：毛 wei / floor wei / 净 wei）
tx前10|N|协议|类|N-1 毛|N-1 floor|N-1 净|N-2 净|备注
0x82513fad|88864518|V3/V3|EXEC|108716539322937|178370076098000|-69653536775063|-64774914884063|净<0（floor 高于毛利）
0x0a0f05cf|88416714|V3/V4|EXEC|138630283006414|57937132797200|+80693150209214|+81657682468814|
0x71de0dc4|88456112|V3/V4/V4/V3|EXEC|142761445723034|80218167370401|+62543278352633|+63492524718233|2×种子 transferFrom 回滚
0xbd33678b|88416716|V3P/V4/V3|EXEC|3328733239268188|74270865974000|+3254462373294188|+3256119814778588|$8.04 净；2×种子 INSUFFICIENT_PROFIT
0xc51434c9|88864500|V4/V3|EXEC|375666496075795|151648383666800|+224018112408995|+229202836017994|2×种子 transferFrom 回滚
0xfc23ee4f|88367828|V4/V3P|EXEC|163682831997262|74947354443800|+88735477553462|+86117600767261|2×种子 execution reverted(空 data)
0xbdb50c59|88864521|V3/V4|EXEC|165692572759996|152919408440000|+12773164319996|+7928406752996|净仅 $0.03
0x3d18f26d|88795430|V3/V2/V2|EXEC|回滚|-|-|-|3 个种子均 'UniswapV2: K'；V2→V2 链路 next-in/prev-out=0.970，疑代币转账税（未验证）
0x0e4560c9|88864558|V3/V4/V4|NWQ(USDG)|383180(USDG raw)|240796689152000|-$0.18|-$0.17|补充：Morpho 有 USDG 流动性；净<0
0x4a6810ac|88367828|V3/V4/V4|NWQ(USDG)|301857(USDG raw)|83779463657000|+$0.09|+$0.08|补充：同上，净 $0.09（不计入主外推）
0x774efc3e|88367817|V4/V3|NWQ|未测|-|-|-|Morpho 该代币余额=0，无法借出
HOOK×8（0x68f7883b/a32e7e52/b50e87a1/63e59b13/27ef57c1/070ca268/65d58710/6eed3782）|—|—|HOOK|回滚|-|-|-|trace 真实回滚 UNMODELED_HOOK

## 3. 外推（窗口 1791951358→1792037663 = 0.9989 天；495 集合普查毛利 $3,134.4；Top20 $1,798.3）
| 口径 | n | 可执行 | 毛>0 | 净>0(N-1/N-2) | 毛利 $/天 | 净利 $/天 [95% bootstrap] |
|---|---|---|---|---|---|---|
| Top20（精确，不外推） | 20 | 0 | 0 | 0/0 | 0 | 0 |
| RAND30 单独 | 30 | 1 | 1 | 1/1 | DEGENERATE | DEGENERATE（k=1） |
| EXT100 单独 | 100 | 8 | 7 | 6/6 | 51.5 | 43.5 |
| 合并 RAND130 → 余下 475 | 130 | 9 | 8 | 7/7 | 41.0 [5.1, 108.8] | **33.7 [1.3, 97.3]** |
- 事件数：可执行 9/130 → 32.9 笔/天（Wilson 17.5–60.0）；净>0 7/130 → 25.6 笔/天（12.5–50.8）。外推到 636 全集（含被剔 141 笔，假设同分布，实为上界）：净 $43.6/天。N-2 与 N-1 结果：8/8 毛利 wei 完全相同（池未被触碰），净>0 均为 7。
- 补充上行：闭环但被 hook 阻断 12/130（9.2%），竞品毛利 $22.5，外推 $82/天（竞品毛利，非我方；需建模 hook 才可达）。UNK 5/130（3.8%）若全可执行至多 +3.8 个百分点份额。

## 4. 盲区与不确定性
- **竞品早 1 块前提**：全部数字假设我方比竞品早到；竞品同样可提速，且仿真未含 bundle/排序/失败 gas。种子仅 3 档（0.5/1/2×），毛利为下界；2× 档常因池深不足回滚。
- **净利集中**：净利和 $9.21 中 $8.04（87%）来自 1 笔（0xbd33678b），去掉它外推约 $4.3/天；样本量决定 bootstrap 区间极宽，不可当稳定收入。
- **NC 机制未知**：101/130 无闭环或金额不连续；其中 Top 事件含原生 ETH 腿不可见的普查口径假阳性：用 receipt Transfer+WETH Deposit/Withdrawal+trace 原生转账重算机器人净流（ETH 按 $2,430），150 笔中 8 笔实算 <50% 普查值（Top20 内 5 笔：普查 $707.9→实算 $60.3，如 0x63e4058e $295.3→-$6.6，机器人净流出 0.1242 ETH 未被普查计成本）。其余 NC 多数确有正净流，但开仓/平仓腿不在我方合约可建模的 swap 事件内（原因未逐笔解明，不作断言）。
- NC 的反证：另有 9 笔代币闭环但金额不连续（下一腿输入仅为上一腿输出的 0.2%–1.1%，其余为"清扫"腿）被判 NC；其中 4 笔 USDG 基准的仍被硬仿，3 个种子全部 'transferFrom reverted'（Morpho 无法被偿还），5 笔 hook 类回滚 UNMODELED_HOOK（stageB_sweepfix.json），佐证它们不是单路径循环。
- **L1 成本**：NodeInterface gasEstimateL1Component 返回 0–32k gas、l1BaseFee=0（节点读数），实际 L1 报价 UNKNOWN；floor 用 estimateGas（含 override）已含节点估计，且 floor=3.9×(gas×baseFee)+2e13 wei（0x70e84845 约为名义 baseFee 成本的 4.6×），偏保守。$/天按 floor 口径；若按名义成本净利更高。
- 价格与口径：USD 用池现价（$2,316–$2,500 随块变）；NWQ 仅 3 条，不进总判。前 3 个早期进程（冒烟/probe/stageA 首跑）seq 重复，其 resp/00001-00004 被后续进程覆盖（后续已改 'xb' 独占写 + 全局 seq）；所有结论只依赖 seq≥112 的后续运行，首跑产物 stageA_routes.json/samples.json 保留未用。
- 竞品并未更早出手的原因未解：同一状态在 N-2 已存在，但竞品均在 N 才成交；可能因其毛利门槛/成本/发现时延，需实盘影子验证。

## 5. 抽核项（均已在节点重放，响应 SHA 一致；取请求原文：`jq -r 'select(.seq==SEQ and .run_pid!=null)|.request_body' requests.jsonl | curl -s -X POST -H content-type:application/json --data-binary @- http://127.0.0.1:8547 | sha256sum`）
1. **成功** 0x70e84845 N-1(tag 0x54c001f) eth_call minProfit=P=152848534652074：seq 811，resp 40B，SHA 7f2a06f2750808e1b78dc15acee51afc0c45550fda70e34ca79467819af32312（ret=0x）。
2. **回滚** 同计划 minProfit=P+1：seq 812，SHA 890b2eeba5d7bacaef2ca771b274d26ad2501beb2c5083287b577a59c1f42fe7（'execution reverted: INSUFFICIENT_PROFIT'）。同计划 trace(minProfit=0, 1×种子) seq 809 SHA 361f6f45058d6c756323c6db3ce4c9ba65f520b8e8793ccf518fab50d7b24ed6（事件 profit=152848534652074）；estimateGas seq 813 SHA 93c66a0126f8b839211506dec3db3579269509736087561e290bc7aa8341a21a（546354）。
3. **回滚** HOOK 拒绝 0xa1d6a79d：seq 799 debug_traceCall，SHA 45f267506546509ded2cabd8e82769f19dc88bd18161b9e1f3a32e033276de72；V2 'UniswapV2: K' 0x3d18f26d：seq 1019，SHA de5aab63bca26bc702830302821681a56a5fe52025638c46619fea960e436175。重放记录：`replay_check.jsonl`（6/6 match）。

## 6. 产物（d3-111-claude:`/data2/t1-slow-capture-sim-20261015T093612Z/`）
- 汇总 `final_rows.json` SHA256 0dd7b6a36950e8cac9db7b5c2494e668abcf4f58da5c01dda9fce6015e444dec（150 行含分类/仿真/净流）；`aggregate_stdout.txt` 2f408484…cab051；`requests.jsonl` a36c732a…a584a053；`stageB_runall.json` b5ec92e1…；`stageB_sweepfix.json` 85d949a0…；`netflow_check_v2.json` f1217260…；`samples_v2.json`/`samples_ext.json`（种子与清单）；脚本 `pkg/`；Mac 侧仅本文件。
- 未完成：5 笔 UNK（ABI 解码异常）未解；NC 机制未逐笔归因；未做 N-3 及以上、未做竞品提速敏感性、未做最优 amountIn 细搜。
