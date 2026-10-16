[DONE] T635 作者离线交付完成；正式执行阻断，待非作者独审及 T1 裁决

完成时间：2026-10-16T23:05:49.226840+00:00。执行器：本任务明确指定的唯一三级 gpt-6.1-sol / high；未另派子 agent。只写本任务新 OUT 与外置 TMPDIR；无 commit、删除、回退、主仓/旧产物改动、SSH、RPC、节点探测、远程写、资金/key、服务或配置操作。角色卡在工作树及 artifacts 对应位置均缺失，未据此扩权。作者现在停止，不做非作者独审。

## 交付与冻结

仅三个代码文件：token_storage_tracer.js、remaining5_reader.py、test_remaining5.py。官方源文件改成 .go.txt 参考文本，不执行。源码与请求批准绑定见 SOURCE-MANIFEST.json、APPROVAL-CONTRACT.json、APPROVAL-DRAFT.json；草案 approved=false，不存在本任务生成的 approved=true 记录。

- `token_storage_tracer.js`：11802B，SHA `06fa49a8a89236c89686cc194d3d853dc40c304c4f1cc11d69be1215d0168dec`。
- `remaining5_reader.py`：28174B，SHA `8d6e0eafbf19ff561457182bd20243dc948c9e9ea77d6b1a009e5eb766c04ddc`。
- `test_remaining5.py`：28352B，SHA `abf3708f897295e02ac615cbd169e2722fce375f50b52a31cd8ab880c8ed332c`。

REQUEST-INDEX.json SHA `80874f910f4860cf0dd6b4e81c5785e024587ac7fcd91fc0cfe0f4a2012a322d`；APPROVAL-CONTRACT SHA `199796f959deea0e90e29ea9c7f42b8a738063657ac6580ea588f435964320b9`。INPUT-MANIFEST.json 列冻结输入；OUTPUT-MANIFEST.json 将所有交付、失败旧件、二级抽查、官方原件与报告列 SHA/大小（自引用manifest除外）。无主仓 git status 全仓扫描。冻结基线实际复核仍为 a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32。

## 固定原始五条

所有 body 位于 requests/，索引包含唯一 role/order/ID/精确字节数/SHA/attempts=1。第4条仅一次 source143 custom debug_traceCall，timeout5s；第5条按原N读头。第2条 latest 只作原健康检查。

| order | ID | role / method | body bytes | SHA256 |
|---|---|---|---|---|
| 1 | 6310 | chain_health / eth_chainId | 62 | `197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a` |
| 2 | 6311 | latest_health_only / eth_getBlockByNumber | 85 | `b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f` |
| 3 | 6312 | sync_health / eth_syncing | 62 | `1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937` |
| 4 | 6313 | source143_exact_hash_custom_trace / debug_traceCall | 14951 | `3a439bec2e984afc9847f837b127c0e39ce014385713bd36439254231093ebe6` |
| 5 | 6314 | N_header_after / eth_getBlockByNumber | 88 | `c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45` |

第4条交易内层原始JSON段为2569B，SHA `b1a4173b44bee979627a3b9913daca0016cda13bec95c35ac9c07ba98258315f`，直接从原始body截取并原字节嵌入新body；测试不是只比较dict。calldata1220B，SHA `670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9`；minProfit=36598387595494，from/to/value 和字段集合保持原样，无 gas/fee/txIndex/stateOverride/blockOverride。完整位置和token证据在 IDENTITY-AND-INNER-TX.json。三个限定地址均为40个hex字符；首地址与原件完全一致，没有自行纠正地址。

原请求 SHA f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434；原响应 SHA914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631。原27的两个N头另保存并比对number/hash。carry55行 SHA aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f，尾hash783ab2076d65728dd902881b5827f321a7117dfdc5bcf2ddb583605bea982ec4，已27、logical6309/raw5686/payload3854582保持冻结。DIAGNOSTIC_ID仍为T600_SOURCE143_EXACT_TRACE_DIAGNOSTIC；legacy531942dc未更改、未打开对应旧账本。

## Tracer的观测范围

storage context仅三个token；DELEGATECALL/CALLCODE继承父storage，codeTarget单列且codeResolution=UNKNOWN。SLOAD/SSTORE step前读db；SSTORE拟值只记proposed，后续same-frame/depth/storage且PC+1、栈长一致才读实际db值。SLOAD/64B KECCAK只从后续栈观察结果，不预填。错误step先检查getError；fault不读stack/memory/depth等其他字段。末步、exit边界、OOG、上下文不符、未完成均UNKNOWN。

64B内存观测拒绝扩展/越界、巨大offset与非64B；原key/preimage两字原样记录，slot/余额关系一律UNKNOWN。帧退出和祖先revert逐层传播，STEP_LOCAL与RESULT_DB_FINAL分开。资格一直UNKNOWN，没有零税、余额槽或生产适格结论。unknownObserved只汇总观测丢失/未确认，正常pre记录保留的UNKNOWN与对应后续completion分离，不把槽语义/资格UNKNOWN改绿。

事件160、帧96、深度64、保留槽32、读取内存末端65536、calldata1536B、累计保留预算88000B均在保留前检查；帧按初始JSON长度+512预留后续有限字段，不先攒无界数组再截断。长输入/错误显式UNKNOWN_TRUNCATED或UNKNOWN_LOSSY；finalStateCoverage缺失显式UNKNOWN。实际Node测试最大RPC envelope为86924B，小于131072B；长输入+Unicode错误样本ASCII/UTF8均8349B。独立小fault事件样本实际达到160帽；大事件先触字节帽的146条样本也保留。节点返回的整个第4RPC envelope另有128KiB transport帽。

## Reader与批准边界

原12个helper逐字复用；HTTP read1段仅缩进抽取，机械一致测试通过。最小transport diff、健康语义diff、逐函数原新行号见 TRANSPORT-MINIMAL-DIFF.txt、HEALTH-SEMANTICS-DIFF.txt、MECHANICAL-REUSE.json。固定endpoint/path、HTTP15s、trace5s、5rps、16MiB/256MiB/25000帽保持；本trace额外128KiB。每attempt先计数，失败保留partial和时间，carry有新attempt即不允许重跑余5或改diag重置。真实HTTPResponse声明62/实收45 EOF负例保留45B且不标完整；无cap+1/read，累计帽先于response写入。

每RPC在共用transport实际request调用前/返回后、headers完成、body完成或错误位置取monotonic_ns+UTC；close异常亦保留采样和body。UTC/mono回拨或缺失拒绝，时间只表示家庭客户端函数边界，绝非wire精准、mtime或Ohio sender300ms。详见 TRANSPORT-AND-ACCOUNTING.md。

**正式入口尚未接线，--run无条件硬拒绝。** 已实现并负测纯本地新任务scope、source/index/trace/5条指纹、carry/tail/counters与固定research carry/lock、非fixture绝对新output及旧路径拒绝。未有经批准host身份/P4证据路径及旧research writer停用证明输入，未猜测、未打开正式锁或远程目录；validate_approval绑定成功后仍拒绝。execute_fixture仅是外置TMPDIR内演练，不能接HTTPTransport，不能称为可正式运行reader。

## 实际验证与已披露失败

最终全套：`test-evidence/suite-1792191757197114000/{command.json,stdout.txt,stderr.txt,rc.txt}`，cwd=OUT，TMPDIR=指定外置tmp，PYTHONDONTWRITEBYTECODE=1，命令`python3 -B -m unittest -v test_remaining5`，rc=0，17 tests / OK。实际JS本体由其中TestTracer.test_actual_js_body_node_official_api_shim执行，Node v22.13.1，12组断言；原始stdout/stderr/rc在test-evidence/node-*，覆盖代理storage、proposed/后值、OOG/子祖revert、错key/未知slot/缺上下文、KECCAK边界/结果、event/frame/depth/slot/byte帽、Unicode/长输入。Node API shim不能替代Geth/RH实际支持证明，本机没有geth。

默认CLI preflight：`test-evidence/preflight-1792191538991026000/`，rc=0；先导入测试模块安装socket拦截，再runpy按__main__执行remaining5_reader.py，无--run参数。stdout为PREPARED_OFFLINE_ONLY_FORMAL_RUN_BLOCKED、network_used=false、run_authorized=false。

首轮`test-evidence/suite-1792190453395558000/`实际rc=1：13通过、机械复用项因baseline pin用相对路径在OUT cwd找不到而失败，已改绝对只读路径并复验；旧stdout/stderr/rc与当时三源码txt快照保留。首轮单测曾在同一Python进程调用main(['--run'])，只命中硬拒绝，未实例化HTTPTransport、未连接，但与用户字面禁止冲突；已移除此调用，最终仅直接测formal_phase_gate，旧证据未抹去。官网直接读取TLS EOF旧证据亦保留。

二级抽查：`acceptance/root-sample-1792191389124837000/`两项JS+真实HTTPResponse EOF rc=0；追加160帽测试后`acceptance/root-final-js-1792191861630444000/`再次JS单项rc=0及source_sha。仅第三测试文件为此追加2行断言及进入指标循环，reader/tracer/index保持该次抽查SHA。二级抽查不是非作者独审。

## 待T1批事项与非作者独审清单

1. 非作者审查3源码、官方API及VM语义/计数/帽；见INDEPENDENT-REVIEW-CHECKLIST.md。本作者未调用独审模型或T1。
2. 裁决同N精确hash对象+第五条原N头核对方案。RequireCanonical字段解析存在不代表TraceCall执行检查，当前未发送该字段。官方master选N后状态，未套用eth_simulateV1 parent语义。
3. 提供正式host/P4边界和旧research writer停用证明的经批准来源及指纹，审查接线实现；之后才能形成新的T1记录/外部SHA。APPROVAL-DRAFT不授权任何执行。
4. 若未来批准仅消费余5：必须现取research同flock，锁内鲜核27/counter/tail/全SHA，每attempt封32，无重置/重跑/回落；trace失败即停。实际节点JS/hash支持仍UNKNOWN，本次不探测，也不为探测增加RPC。
5. 新远程output仅路径草案，未stage/初始化。任何后续动作仍需正式放行流程；本次停止在可供非作者独审的离线文件。

现余额矩阵无法补齐pool输出扣减、EXEC付款后与贷款方净额。原矩阵只读保存，腿2/3 recipient-before按JSON原路径/calls/5与/calls/10解释，不改旧正文；Morpho名称沿Root冻结证据，不新增名称推断。该tracer只提供历史精确点raw observables，不承诺生产税资格。
