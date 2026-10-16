[DONE] T640 同一作者定向收口完成；本轮0真实RPC，待主控冻结与非作者复核

同一 gpt-6.1-sol/high 作者续作，未另派模型或agent。仅写新OUT/TMPDIR；旧R1、a319基线、主仓与旧产物只读，无git/SSH/节点网络/真实HTTPTransport/CLI --run/stage/生产操作。当前未获余5批准，未生成approved=true。

## 五项承接

| T1K条目 | 实际承接与边界 |
|---|---|
| 1 正式五读入口 | 已实现run_authorized：固定新T640批准来源+外部整文件SHA，严格contract/T1字段，两次审批校验；已有研究同flock内核当前边界、55行carry/已27与帽后才创建已审HTTPTransport，复用同一个execute_locked。没有provider/path/bypass CLI。离线仅mock认证/环境/transport，另对真实验证器作缺错批准负例；未来T1真文件尚未签发。 |
| 2 T629/T632原件 | 实取proof78926496025887c4691c61f5e1a8c9126889d8b1cfab9b3f3511b39788cfd654；源于T629，T632同原件。复用T630已审/data2边界及四helper原字节，限定两旧scope/PID和legacy只读核对。没有新增跨主机P4路径或整机未知writer证明；T629原预飞本身无P4探针，本轮未查询节点/P4。 |
| 3 预算/上下文去重 | R1实际冻结版已是初始frame JSON+512，真实61零storage实测不halt，并非意见中固定1800稿。R2仍补齐精确已知字段序列化预留、闭帧释放、实际字节与peak reserve分列；operation改为frame上下文引用，enter.from与step.caller分列。88000/160事件/96帧/64深度/32槽和128KiB响应帽均未提高。 |
| 4 原件61帧回归 | 914329a6原响应完整61树（CALL18/STATICCALL24/DELEGATECALL19），input合计7092B，root step/result+60 nested enter/exit；低0x64仍保留frame和原input，不注入其step。零storage全部保留不halt；再注入有界storage/KECCAK压力，达到132事件时截UNKNOWN。没有据此声称真实opcode容量足够。 |
| 5 官方身份语义 | 官方goja.go+core/vm/evm.go支持frame.getFrom/getTo与scope.Address/Caller的区分；19个DELEGATECALL独立核代理storage/codeTarget与from/caller。Node仅API shim，无本地Geth，无RH支持证明。原交易/calldata/minProfit/from/to/value/N不变，无override。 |

完整映射在T1K-TO-R1-R2-MAPPING.json。意见点名ad990120/a7a795f8/384d4476是移动稿前缀，未取得其完整文件，不冒充当前基线；真实R1最终为tracer06fa49a8/reader8d6e0eaf/testabf3708f。reader永久STOP在R1最终仍存在，确已修；49帧halt结论不套给最终R1。R1最初容量回放每帧注入step共61，最终R2按低0x64不注入step共60；二者均为容量刺激而非历史opcode。

## 实测与冻结

最终全套：test-evidence/suite-1792192903196795000，命令python3 -B -m unittest -v test_remaining5，cwd=OUT，指定新外置TMPDIR，PYTHONDONTWRITEBYTECODE=1；command/stdout/stderr/rc完整，26 tests、rc=0。

真实61零storage：实际frame JSON 41933B，规范RPC包装42649B，最终charged42649B/余45351B；执行过程peakReservedEnvelope43749B/当时余44251B。worst是具体未来字段的序列化预留，不能当实际保留字节。原件只提供type/from/to/input和调用树；60个非storage STOP是驱动step建立上下文的离线刺激。

真实61树全部建立后，注入合成SSTORE/64B KECCAK及后续db/栈刺激，34轮尝试后132事件（66 operation+66 completion），保留61帧；peak reserve87865B/余135B触帽，最终规范包装86127B，halt/truncated/unknownObserved均真、coverage UNKNOWN。raw result与完整61行映射保存在real61及real61-pressure原stdout JSON。压力opcode/值不是历史事实，160事件是否容纳实际source143仍UNKNOWN；一般160事件/帧/深度/槽帽与OOG、revert、64B边界、长输入/error、EOF/累计帽沿继承测试实际通过。

二级抽查acceptance/root-two-samples-1792192950665248000两项rc=0：真实61容量、正式mock正路径；不是非作者独审。默认CLI preflight的test-evidence/preflight-1792193025755533000 rc=0，先安装进程socket拦截再runpy __main__，无--run参数。Python和Node均拒socket/connect，无本地HTTP server或真实HTTPTransport。

成功mock完整清单见FORMAL-WIRING-BOUNDARIES.md和最终formal-wiring JSON：替换validate_approval、check_current_boundary、HTTPTransport工厂、四正式路径常量及time.sleep属性。真实执行load_plan/endpoint、路径比较、lock regular/open/flock/inode、锁内require_frozen_start、帽、execute_locked/O_EXCL/hashchain及全部响应校验。另TestActualLocalBoundary实际执行本机隔离fs/no-symlink/stable read、原proof789验证及known-facts校验，只有legacy内容和OS probe返回注入；缺/错批准、旧路径、symlink、旧attempt/cap/健康/role/ID/N头/partial负例分开测试。不把mock成功称真实T1/AMD/P4验证。

失败保留：suite-1792192579943040000 rc1，23/24过，pressure发现最终halt的两bool仍按worst false计费，多2B（86161 vs86159），已修且未越帽；suite-1792192706707167000 rc1，25/26过，fixture跳过低地址的字面值误写0x1而实际原件是0x64，导致step断言61 vs60，已改为原件0x64。旧日志/源码txt快照保留。旧formal mock标签ONLY不完整，最终已列全mocked_components。R1所有94个manifest内输出SHA均未改，a319仍a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32。

## 请求、批准和交付

| order/ID | role/method | bytes | SHA256 |
|---|---|---|---|
| 1/6310 | chain_health/eth_chainId | 62 | `197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a` |
| 2/6311 | latest_health_only/eth_getBlockByNumber | 85 | `b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f` |
| 3/6312 | sync_health/eth_syncing | 62 | `1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937` |
| 4/6313 | source143_exact_hash_custom_trace/debug_traceCall | 18938 | `c87565616029c7816f83d1cc9a776d06953075ee21624c988438b0d9bb879e02` |
| 5/6314 | N_header_after/eth_getBlockByNumber | 88 | `c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45` |

原内层JSON直接截取后原字节嵌入新第4body，2569B/SHA b1a4173b44bee979627a3b9913daca0016cda13bec95c35ac9c07ba98258315f；calldata1220B/SHA670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9，minProfit36598387595494。INNER-TX-IDENTITY.json含原字节相等与dict双重证据。固定hash对象+第五条原N头沿R1方案，不发送/虚称requireCanonical生效，不套eth_simulateV1 parent语义；health latest不作trace状态。

正式批准源固定/data2/liq-research-scope/approvals/T640-execution-approval.json，必须由未来T1提供外部64位整文件SHA。contract绑定新任务scope、同T600 diagnostic、3源码中的reader/tracer、index与5body、N/hash、固定路径/proof/carry/旧scope/PID及帽。APPROVAL-DRAFT仅false。FUTURE-ARGV固定/usr/bin/python3 -B /data2/liq-t640-prepared-20261016T225217Z/remaining5_reader.py --run --approval-sha256 <T1整文件SHA>；唯一占位无有效SHA，argv_ready=false，不能当已批准可执行命令。本轮没有发送/部署该命令。

三文件完整最小diff在diffs/R1-to-R2-*；a319 transport对照及MECHANICAL-REUSE证明12原helper/read1段与T630四helper逐字一致。INPUT-MANIFEST、SOURCE-MANIFEST、OUTPUT-MANIFEST及FIXTURE-OUTPUT-MANIFEST列来源/大小/SHA，包含原独审意见、所有command与失败旧件、二级抽查；OUTPUT清单排除自身解决自引用。

- token_storage_tracer.js SHA `66f4017cf8152efb460a6dcc17c24874949b8a4e5675cc8fa2a61435d9c0c105`。
- remaining5_reader.py SHA `84e23e1a0cfdc143df81ef2681dc3298f65d24cc6eaf6025b91eff6ebb18cefb`。
- test_remaining5.py SHA `476bf579618464e15aa566d4a8e55d61f88d48f2514c88d74336b15c544d67a0`。

REQUEST-INDEX SHA `0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2`。APPROVAL-CONTRACT文件SHA `af60c3e3426c459c9a6e3444b48f691cc7d7539fcbd606e22aafa332f9ee13e7`；其canonical contract指纹 `9eab48f50ae567add496f18102145fa026de2f654426f7f86c637112b204c078`，两者序列化不同不可混用。

作者现在停止。五项定向离线承接已完成；等待主控冻结/非作者复核及未来新T1明确批准、整文件SHA。RH JS/hash/API/5s实际性能仍UNKNOWN，原callTracer没有opcode数量；本次结果不构成生产PASS或税资格，余5保持未消费。
