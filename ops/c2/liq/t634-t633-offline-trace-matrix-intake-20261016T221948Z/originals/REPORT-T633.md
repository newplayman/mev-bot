[DONE] T633

# T633：历史callTracer逐腿双边余额归因

## 结论

- 已按归档原始请求/响应SHA离线重算。request `id=6308`、block `0x5608302`（N90211074）、真实`from=0xb984…fa91a`、`to=0xfa63…19abe`、`value=0`；原请求有第三个trace选项对象（`callTracer`配置），**没有state override**。calldata保留原`minProfit=36598387595494`，未改动。
- 从ABI `ArbPlanN`与每个V3 swap frame独立解出3腿。每腿：recipient实际余额增量等于swap返回signed delta推得的名义输出；pool输入token的直接`balanceOf(pool)`两次读数夹住EXEC付款CALL，差值等于名义输入。DELEGATECALL按代理token外层CALL的子帧计，不重复计入transfer。
- 未在任一swap子树中找到pool输出token账户的直接余额读数；也没有EXEC中间币付款后的直接余额读数、Morpho贷款方余额前后读数。因此这些缺口仍为UNKNOWN。WETH `EXEC`在原模拟执行前为0，trace最终读数为233657375154943；仅是该历史模拟的余额差，不代表已赚收益、生产税许可或可外推金额。
- root无`error`字段，且无`output`键；无`output`不作错误。61帧=根CALL加60个子调用节点（CALL 18、STATICCALL 24、DELEGATECALL 19）；17是这些节点中`input` selector为`balanceOf(address)`且类型为外层STATICCALL的数量。delegate子帧算在61中，但不算成额外token余额读取/transfer。

## 逐腿矩阵（所有数量均为原始整数单位）

| 腿 | Pool；tokenIn → tokenOut；方向 | 名义输入 → 输出 / minOut | recipient余额前→后（增量） | pool输入余额前→后（增量） |
|---|---|---:|---:|---:|
| 1 | `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`；WETH `0x0bd7…ad73` → `0x5fc5…d168`；zeroForOne | 39423525578521739 → 95843666 / 95747823 | 0→95843666（95843666） | 5853620406944563908946→5853659830470142430685（39423525578521739） |
| 2 | `0x40521592c1698c730b85f2e0f3c1a59b33ae2f98`；`0x5fc5…d168` → `0xaa07…28a3`；zeroForOne | 95843666 → 2876654484792665124208 / 2873777830307872459084 | 0→2876654484792665124208（2876654484792665124208） | 42570553459→42666397125（95843666） |
| 3 | `0x34f73f488309208b8cb6012eb47ffeb086ca1c2d`；`0xaa07…28a3` → WETH `0x0bd7…ad73`；oneForZero | 2876654484792665124208 → 39657182953676682 / 39617525770723006 | 0→39657182953676682（39657182953676682） | 486233793349364052924344→489110447834156718048552（2876654484792665124208） |

逐腿原始pointer、完整input/output hex、pool前后读数及recipient读数见`BALANCE-MATRIX.json`和`FRAME-INDEX.json`。关键证据：

- 腿1 swap `/result/calls/2/calls/1/calls/3`；pool输入余额`.../calls/3/calls/1`、`.../calls/3/calls/3`，EXEC付款前读取`.../calls/3/calls/2/calls/0`，转账CALL`.../calls/3/calls/2/calls/1`；recipient前后读数`/result/calls/2/calls/1/calls/0`、`.../calls/1/calls/4`。
- 腿2 swap `/result/calls/2/calls/1/calls/8`；pool输入余额`.../calls/8/calls/1`、`.../calls/8/calls/3`，EXEC付款前读取`.../calls/8/calls/2/calls/0`，转账CALL`.../calls/8/calls/2/calls/1`；recipient前后读数`.../calls/4`、`.../calls/9`。
- 腿3 swap `/result/calls/2/calls/1/calls/13`；pool输入余额`.../calls/13/calls/1`、`.../calls/13/calls/3`，EXEC付款前读取`.../calls/13/calls/2/calls/0`，转账CALL`.../calls/13/calls/2/calls/1`；recipient前后读数`.../calls/9`、`.../calls/14`。
- EXEC WETH初始读数`/result/calls/1`=0；三腿后、root结束读数`/result/calls/3`=233657375154943。Morpho余额没有`balanceOf(Morpho)`直接前后读数。

pool输入差来自pool账户token balanceOf的可见前后值，绝不由transfer参数代替。名义transfer calldata/可能存在的Transfer日志本身不证明pool输出侧实际扣减，也不能单独证明所有税方向。

## 最小补证与预算

本任务新增RPC数为**0**。以下仅为后续可评估的最小探测，不代表已获准或已验证：

| 未决量 | 建议请求类型 | 最小预算与限制 | 同一模拟内部可见性 / 当前状态 |
|---|---|---|---|
| pool输出token实际扣减、EXEC每腿付款后余额、Morpho贷款方代币净额 | 在完全相同的原`debug_traceCall`交易、N90211074及无state override上下文上，尝试一次自定义tracer版`debug_traceCall`，跟踪相关token transfer执行上下文和余额storage写入；一次结果合并覆盖三类地址 | 1读；响应字节帽128 KiB；不改变交易字段或区块上下文 | 若客户端支持该tracer并能可靠映射代理/实现存储槽，可在同一模拟执行内部观测；本归档只有`callTracer`能力证据，故支持性与可解释性均UNKNOWN。不能声称已可取。若不支持，需重新评估替代方法和读预算；现有5条余读未获授权，本次不发请求。 |
| Morpho最终贷款方净额备选 | `debug_traceCall`配`prestateTracer` diffMode | 1读；响应帽128 KiB | 可能只提供顶层执行最终状态差，不能代替中间过程观测，且token代理余额slot映射能力未验证；单独不能解决pool输出扣减/EXEC付款后余额，当前UNKNOWN。 |

在另一个同高度`eth_call`或`debug_traceCall`读取的状态，只是同一历史区块初态下的另一模拟，不能充作原调用中途状态。实时候选300ms仍需包含全部本地准备时间；网络/异步取证和审证不计入“已满足”，也不假设可在300ms完成。

## 复现与文件

- 离线脚本：`analyze_trace.py`；显式输入参数、固定request/response SHA，不访问网络。输出：`FRAME-INDEX.json`、`BALANCE-MATRIX.json`。
- 测试：`test_analyze_trace.py`，4项通过：socket禁止、错误SHA负例、delegate去重、逐腿recipient与pool输入差配对。最终分析rc=0，测试rc=0；早期失败命令和完整stdout/stderr/rc均保留。
- 原始输入：request SHA `f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434`；response SHA `914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631`（30592字节）；carry SHA `aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f`；原冻结Sol源码SHA `1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e`。原件未写。
- 输出清单与SHA：`MANIFEST.json`（独立计算的manifest SHA见交付消息）。所有新建文件仅在任务指定OUT内；未修改生产/候选代码、输入、旧原件、git或carry；没有RPC、资金动作或生产状态变更。
