# T240 R5 → 慢线 sender 字段合同（待一级审，未写适配代码）

依据：一级2026-10-15T18:18Z。以现sender必需字段与严格语义为准，影子补来源，不降低sender校验。当前只是字段/来源审查稿；R5扩库与T044 rebase分别由既定作者接续，本文不启动重复写码或真钱路径。

冻结审查对象：
- consumer：`ops/c2/liq/rh-slow-arb-sender-T044-20261016T173500Z/production_arb_sender.py`，SHA `ba3b76a2496af731d82c94e1338c71ea660aa86da03290b8caed9379bbf74d90`（当前被拒版本，映射依据；rebase后须重核）。资金闸/冻结签发原语复用已获一级采信；整体仍NOT_READY。
- producer现有：R4 package/shadow_pipeline.py:905–945（R4总manifest `be2843b8…`）；真实候选 `ops/c2/liq/r4-first-positive-three-blocks-20261015T174500Z/candidate.original.jsonl`，N89403692，slack0，incomplete=true。
- 冒烟/账本唯一权威：T045修完F1/F2/F5后的新版本，SHA待T238交付。当前46a7201d/78646f76仅为增量基线，T046 SUPERSEDED-WRONG-BASELINE。不得让sender再自行从R8分叉。

## 1. 候选顶层字段（21项必需键）

| sender必需 | R4现有 | R5补齐来源与严格规则 |
|---|---|---|
| `schema` | `rh-arb-sender-input/v1` | 输出consumer已定义`rh-arb-candidate/v1`；不是只改名，下面全部语义均须满足 |
| `boot_id` | 缺 | 在实际影子运行/交付主机读`/proc/sys/kernel/random/boot_id`；须与sender同boot。不能复制接收机boot掩盖跨机mono |
| `producer_sha256` | 缺（registry/source.name不等价） | 实际运行producer源/已冻结入口SHA，必须对应config中真实文件；依赖闭包另绑manifest，不伪造为sender或registry SHA |
| `sequence` | `source.seq` | 单boot严格整数序号，重启/重放单列，原件保留；不能序号重复后当新机会 |
| `trigger` | `BLOCK_TRIGGER` | 原值保留；事实必须来自实际触发块，不能把历史重放标CURRENT |
| `source_mono_ns` | `source.mono_s`为生成时刻、浮点秒 | 新采**原触发到达**的monotonic_ns，不把旧候选生成时间冒触发时间、不补造纳秒精度 |
| `received_mono_ns` | 缺 | 同机候选交付/入队时刻的monotonic_ns（一级须确认命名语义）；必须与source同boot，sender真实消费时间另测，排队计入候选至签前延迟。不得在消费前重写使旧候选变新 |
| `received_utc_ns` | `source.utc`只有秒 | 同一交付事件time.time_ns，原始记录；不从当前时间“刷新”历史记录、不用秒字符串补伪精度 |
| `quote_N` | 同名 | 明确canonical块N，整数；禁止pending/模拟生成虚拟块号混入 |
| `quote_hash` | 同名 | eth_getBlockByNumber(N)原件hash；sender仍独核 |
| `quote_base_fee` | `quote_baseFee` | 同N header baseFeePerGas转wei整数，可有lossless命名映射与原件关联 |
| `quote_state_hash` | `quote_stateHash` | 同N header stateRoot；UNKNOWN不能当零hash |
| `registry_sha256` | 同名，但R4值e750aab4… | **当前sender固定ea9bd6ac…**，不可直接复制R4值；同一真实registry文件、双方身份规范与资格重绑后才一致。R5扩库不能自动越过sender原9路线范围 |
| `route_id` | txhash+legs_digest | sender规范是txhash+sha256(ABI编码(legs,quote,amount=1,minProfit=0,deadline=0,maxBlock=0))，须按consumer `prepare():175–176`实际重算，不能拿R4摘要算法硬套 |
| `amount_in_wei` | 同名 | 同当前状态寻优且最终ABI amount精确相等，不沿用历史金额冒优化 |
| `calldata` | `calldata_hex`+SHA | 完整canonical executeArbN ABI，动态字段同N；lossless改名后仍带原SHA核。消费者要求plan.maxBlock=N+1、deadline∈[header时间, +60s] |
| `nonce` | 缺 | 同一epoch真实只读latest/pending事实且两者一致；C006对账来源另核。不得凭历史probe或0填值，不制造发送意图 |
| `prepared_max_fee` | 缺 | 同N/baseFee规则3×baseFee的准备上界，整数wei；真正签前仍由sender min规则及帽重核，R5不替用户设资金闸 |
| `survival` | streak摘要+raw_refs只有本N | 至少N−2/N−1/N三份独立canonical状态的**同一最终calldata/amount**精确模拟原件，按高度排列；跳块/UNKNOWN/回滚不能补0或从采样跨度推slack≥2 |
| `estimate` | raw_refs有estimateGas，但calldata是初始2e13版本 | 新采**最终calldata**同N eth_estimateGas的包裹引用；必须与sender精确params一致；不能仅把旧ref改名 |
| `cross_sender` | 缺 | 只引用已审只读对账工具**同轮**真实输出文件与SHA，含真实C006 journal来源/当前head/hash/nonce latest=pending等；缺工具/原件则PENDING，R5不得造RECONCILED或写生产账本 |

每行不可满足时输出缺口和incomplete，不能为通过consumer给默认0/True。当前21项AST键集/整数动态键清单写在consumer-required-fields.json。

## 2. raw包裹合同（不仅是字段改名）

consumer `bound()`要求所有引用为`{path, sha256}`：真实文件必须存在、resolve后在同一证据root内、SHA逐字匹配。R4 `{path,line,seq,kind,sha256}` 指向共享JSONL某一行，不能直接给它当独立JSON文件引用。影子侧必须将**原始请求/响应字节**原样导出到新唯一文件，另产包裹metadata；不覆盖旧raw，不改JSON序列化后冒原SHA。

metadata至少：`producer_sha256`、`boot_id`、`http_status`、`request:{path,sha256}`、`response:{path,sha256}`；survival另有`quote_N/quote_hash`。请求id/params/response id、非error、result非null必须逐项闭合。HTTP状态必须来自实际response对象，不能由“有result”倒推200。包裹源与producer代码绑定，两个路径不跨root、不接受symlink逃逸。

**请求形态不兼容**：当前sender `simulation():122–128`硬钉：
```
eth_simulateV1([
 {blockStateCalls:[{calls:[{from:EOA,to:TARGET,value:"0x0",data:FINAL_CALLDATA}]}],
  validation:true, traceTransfers:true}, hex(N)])
```
R4实际使用`validation:false`且无`traceTransfers:true`。**不能改写旧请求冒同SHA或复用旧响应为新请求**；R5须按consumer形态真实只读重采并核Ohio能力与语义。缺支持则报具体错误，不在sender删比较项。独立金额/路线模拟仍须同起始状态隔离，不能把共享后态calls当独立对比。

## 3. 前置闸、当前事实与验收

- 同boot时钟：当前consumer要求0≤now−received≤300ms，0≤received−source≤250ms；此处是已有代码事实，不等于已达慢线≤250ms。若慢线任务预算调整需要改代码，由原作者走既定审查，不让R5改消费者判据。
- 当前首阳性真实raw只足以证明本N，后N+1..N+3已被家庭独立复算为真实回滚。**不得**将其改为slack≥2正例。它可以作为“经过schema解析后因缺连续存活而拒绝”的真实golden拒例；正向golden仍待真实三块来源。
- schema通过不等于准入：smoke canonical≥15、借款容量/逐跳身份/资产快照、资格两角色与golden/readonly语义、C006、预算锁账均由consumer独核，缺证不发。
- 验收至少三条原件重算：一条真实R4阳性只应保持slack0；一条缺boot/跨boot或伪mono必须拒；一条真实三块正例若尚无则PENDING而非fake。损坏SHA、ID错配、params false/true差异、registry不同、缺HTTP来源、path逃逸均拒。
- 后续分工：一级审此表后，由**R5影子作者**实现生产者兼容输出；T044依赖rebase由**t2-liq原作者**在T045修复版上做，本线不另派作者也不向t2发指令。映射实现不能解除sender原route registry固定绑定，扩库需要另明确资格源并重审。

## 4. T044裁决登记（无本轮写码）

整体REJECT；资金闸与冻结原语组件已收。慢线目标≤250ms，真实网络延迟UNKNOWN；≤10ms只属Rust G2。现代码约500行 vs 规格300，所谓600来自已作废一级文本，不是用户授权，不能记已放宽。后续变更由既定作者处理：全路径revert/UNKNOWN计时、fsync合批保全逐raw、官方长连接复用、当前路线子集刷新/候选前预热、Linux依赖闭包、qualification角色语义、run(live)的test_only拒绝。本文只交接口合同，不擅自写新发送代码。
