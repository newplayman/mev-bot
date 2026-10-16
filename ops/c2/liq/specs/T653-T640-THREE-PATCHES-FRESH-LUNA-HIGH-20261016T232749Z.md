# T653 新会话gpt-6-luna/high：冻结T640后三项小补丁
你是新luna/high执行器，没有旧作者会话大上下文。完整具体修补要求在本提示，不依赖排队消息。当前T640作者自然退出后控制器已冻结三源字节至BASELINE-SOURCE-SNAPSHOT.json。旧ROOT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t640-same-author-directed-closeout-20261016T225217Z/evidence。新ROOT/OUT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/evidence，TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/tmp。
仅将旧ROOT的token_storage_tracer.js、remaining5_reader.py、test_remaining5.py复制进新OUT并定向改这三个文件。原报告/旧测试/失败原件全部只读保留；不重写其它逻辑、不复制缓存/巨测试产物、不创建额外源文件。数据manifest/报告不是新代码藏身处。
旧三文件SHA以控制器BASELINE-SOURCE-SNAPSHOT.json为唯一开工基线，复核后再动。若旧作者已补某一项，直接核其原件/测试后保留不重复改；其余缺项最小补丁。
实际61帧原证只读：工作树ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z（内originals/raw/responses/5685-6308-debug_traceCall.json或已解包对应路径），SHA914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631。优先沿旧test_remaining5.py既有真实61帧fixture/原证映射，不全仓搜索。
只读官方API已收在旧ROOT OFFICIAL-SEMANTICS-T640.md；Geth custom tracer exit frameResult.getOutput是正式API，勿自定义mock冒接口。
只补下列已有要求，最多3个源/测试文件：token_storage_tracer.js、remaining5_reader.py、原专项tests。原collector a319与请求完整tx/N/hash/minProfit/顺序/次数/diag累计/权限保持。0SSH/新RPC/生产写/锁/私钥/签发，不生成批准true，不stage。余5未批准支出。所有测试仅内存/离线fixture，不调用真实HTTPTransport。不要扩大研究/重包装旧失败。

## 1 同次balanceOf实际返回（T643原要求，此处直接消费）
T1K当前独审JS66f4017cf8152efb460a6dcc17c24874949b8a4e5675cc8fa2a61435d9c0c105 exit只有getError，没有getOutput，未落实。仅三token storage上下文且selector70a08231相关帧，exit调用官方frameResult.getOutput取得实际output.length；无error且恰32B才拷32B hex，其余UNKNOWN，禁止将长返回全量编码/复制。DELEGATE单独关联外层/storage，不双计；祖先rollback/fault保持UNKNOWN/不能当持久写。slotMeaning仍UNKNOWN，数值相等不冒生产税或任何范围资格。不能拿不同请求旧callTracer返回绑定本次SLOAD。
新增输出必须进入真实61帧容量fixture（CALL18/STATICCALL24/DELEGATECALL19），含实际calldata形状。128KiB总响应/事件硬界/5s不变，精确计费保留量；无错误32B/错误/短长输出/DELEGATE/祖先回滚反例，用真实API形状测试。原callTracer没有opcode数量，不能猜储存事件足够。既有T640正式入口/紧凑容量如已修并有证据，不重复无关改造。

## 2 正式异常网络/attempt状态必须如实
当前reader84e23e1a0cfdc143df81ef2681dc3298f65d24cc6eaf6025b91eff6ebb18cefb main所有异常固定network_used=false。已发HTTP后health/trace失败会虚报0网络，虽carry计attempt。修为真实可证明的attempt状态；未知则UNKNOWN并指向原carry/原件，不伪false、不把计划/测试当网络实证。已尝试和实际网络字节是否已发要区分，单靠mode不能证明实际发生；前置拒绝只有可证明未调用transport才false。
必须测：前置批准拒绝0调用；首HTTP尝试后health失败；trace响应失败/partial；正式路径成功；fixture全离线。异常报告给实际attempt/carry可观测值或明确UNKNOWN及carry路径，不为输出报告额外请求/重试，不吞没原错误，不重置attempt。

## 3 carry_end与锁内真实账本一致
execute_locked目前只更新counters/last_sha，rows和diagnostic_attempts仍启动55/27。成功5条后真实应65/32（每attempt双行）；账本自身正确但结束报告错。用锁内真实重放或准确更新返回carry_end；成功/中途失败报告不能虚报余量。与既有成功用例的实际carry逐字段比较（rows/diagnostic_attempts/logical/raw/payload/last_sha），固定27+5封顶32仍拒第33且不重跑旧attempt。只能调整报告/读回逻辑，不改cap/计数规则/权限。

## 交付验收
保留T640所有原件，新包精确diff/全部源SHA/正式5请求SHA与旧27不漂证；只跑必要回归，给原始stdout/stderr/rc与实际测试名。每一项列实际源码行、原件测试路径和SHA，缺失如实写NOT_READY。要求不是排队已送达即完成，必须源码与测试实际消费。完整manifest与REPORT，仍只组件待审，不冒RPC已执行/税可用/生产ACCEPT。输出<=200行/12KB。

额外收口纪律：最终diff仅上述三源/测试文件。报告将新旧SHA、每项具体变更/测试输出列清，结果由根级gpt-6.1-sol逐SHA独审后裁，不自行称独审或生产PASS。不再委派子代理。无需git提交或改TASKS/主仓报告。
