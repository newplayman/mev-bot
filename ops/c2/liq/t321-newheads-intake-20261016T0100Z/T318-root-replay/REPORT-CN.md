# T318 T313报价准确度非作者high复核报告

## 1. 复核裁决分级汇总（按Scope分离）
- C类离线同输入精度复核：【PARTIAL_ACCEPT】。15笔FOUND同输入同状态下，输出误差中位数=0.000000%(<=1.0%)，最大值=0.003046%(<=10.0%)，毛利误差中位数=0.000000%，最大值=0.024769%；离线单块复现数字精度成立。
- 跨金额126x赢家推论：【REJECT】。原作者关于'赢家仅借贷小额并净收9.27e13wei'的解释缺乏winner实际借贷amount/raw证据支持(仅根据本地毛利/赢家净收益比值125.80反推)；按规范根因必须更正为UNKNOWN；禁止把不同金额赢家净额作为accuracy基准。
- 新交易生产准入判定：【REJECT】。总样本16笔中1笔为NOT_FOUND(无法折算同输入误差原因系未产生报价点)，且样本仅覆盖单块历史状态，原generate_final_evidence.py存在写死叙述防造句违规，不可将单块数字证据泛化为全状态生产准入。
- 逻辑风险与收集器防护：【PASS_WITH_RESERVATION / FLAGGED_INADEQUATE】。原程序第304行存在'trace成功无条件覆盖eth_call错误分支(revert=False)'的代码逻辑缺陷，但经逐笔核实，现15条原件的30次eth_call均成功返回'0x'，30次traceCall均无error且成功抛出ArbExecutedN事件，故该逻辑缺陷未污染现15条原始证据；原运行脚本run_eval16.py仅使用urllib直连127.0.0.1:8547，缺少Spec规定的默认socket拦截层、缺少<=16MiB响应体上限防护、缺少syncing/head_age>30s健康轮询暂停恢复机制；只列入collector瑕疵，不得重跑。

## 2. 核心指标与离线Raw数字重算
- 样本规模：总样本=16笔，FOUND并精确模拟=15笔，NOT_FOUND=1笔，REVERT=0笔，DEGENERATE=0笔。
- amountOut输出误差：中位数=0.000000%，最大值=0.003046%（Index 16）；14笔输出差异为0 wei（误差0.000000%）。
- exactGross毛利误差：中位数=0.000000%，最大值=0.024769%（Index 16差异2888721547975 wei）。
- 无法折算说明：Index 14（0xd1220d0a）为引擎NOT_FOUND未生成报价候选，无法折算同输入误差原因是未产生报价点。

## 3. 重点核验项明细（≥3条逐wei详细复算）
- Index 16(126x高估笔, N=88795866): 输入83185596975141545 wei，本地输出94851341399631780 wei，精确模拟输出94848452678083805 wei，差值2888721547975 wei，输出误差0.003046%，毛利误差0.024769%。跨金额126倍缺乏赢家raw借贷支持，根因更正UNKNOWN。
- Index 02(V2集成笔, N=88414792): V2池0xd95e8e2c(feeBps=30,0.30%)与V3池串联，输入449735970480069620 wei，本地与链上精确输出均为450691199681159445 wei，差异0 wei(误差0.000000%)，毛利955229201089825 wei差异0 wei。
- Index 05(PancakeV3笔, N=88367804): PancakeV3池0xf4d0171f(fee=50)与UniswapV3池串联，输入923964319746363765 wei，本地与链上输出均为924668405987707021 wei，差异0 wei(误差0.000000%)，毛利704086241343256 wei差异0 wei。

## 4. 原始材料完整性与环境校验
- 原作者PID: 27849，复核人真实PID: 42836，派单SHA: 939c9eb2367ef6b1...，规范SHA: ddaa79d5ff306981...。
- 冻结ArbExecutorV3 runtime SHA: adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4(匹配=True)，部署地址0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe，slot2 locked=1 override。
- 原始14文件MANIFEST核对：0差错；60 raw response SHA与requests.jsonl核对：0差错；30次eth_call与30次traceCall执行0错误。
- 原程序generate_final_evidence.py硬编码结论违规已纠正；原数据可采，现已建立独立纯离线按数生成复核产物。
