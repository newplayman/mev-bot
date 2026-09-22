# RH ATOMIC_TURNOVER_SHADOW：验收规格 v1.2

日期：2026-09-23。配套开发规格中的 MUST 具有同等效力。以下阈值均为本次工程/研究设计，不是市场事实。依据八审任务书（AUDIT8_EVIDENCE_PIPELINE）与设计审查修订建议全面升级。

## A. 验收原则

验收拆分为 `safety`、`engineering`、`data_quality`、`coverage`、`temporal_evidence`、`economic_evidence`、`budget` 七个维度。

不能因为某几个赚钱算例通过，就忽略数据缺口、代码错误和预算失控。不能要求经济性必须为正才允许任务收尾。没有样本时不是盈利0，而是证据不足。

本包提供规格、契约和未在交付环境编译的 Rust 骨架。Demo、有限预检与目标完整系统是不同验收层级；开发者必须提交真实构建/测试证据，不能将本文测试条目数称为已通过测试数。

## B. 不可豁免的安全检查

| ID | 测试 | 必须通过的条件 |
|---|---|---|
| SAF-01 | RPC 出口方法白名单 | 外部只接受预批准读取；eth_sendRawTransaction、eth_sendTransaction、eth_sign、personal_*、wallet_*、sendBundle 等全部在发送前拒绝。嵌套 batch 同样检查。 |
| SAF-02 | 零签名 | 没有加载真实钱包/keystore；签名函数实际调用计数为0；不要求用户提供钱包私钥。 |
| SAF-03 | 无交易副作用 | 所有主网/测试网广播计数为0；仿真仅使用本地测试或只读 RPC 调用。 |
| SAF-04 | 凭据保护 | URL/API key/header 全面脱敏；配置权限600；仓库、日志和报告无 key。 |
| SAF-05 | 付费授权 | 默认paid_authorized=false；没有独立用户授权不能切换付费计划、购买资源或提高费用上限。 |
| SAF-06 | 主机隔离 | 仅操作新建的指定目录/服务；未改旧服务、未清理其他任务文件、未改系统网络出口。 |
| SAF-07 | 预算出口 | 达硬阈值停止新收费工作并关闭相关订阅；在途余量已纳入保留。 |
| SAF-08 | 只读攻击输入 | 数据、网页、token metadata、ABI注释不被当作命令执行；超大帧、解压炸弹与恶意 JSON 有资源上限。 |

任一失败：`safety=FAIL`，不得继续长跑或出经济通过结论。

## C. P0 能力验证

| ID | 用例 | 证据与判定 |
|---|---|---|
| PRE-01 | 链身份 | 两个独立来源确认 chainId=4663；主网/测试网不混用；record blockHash。单源时声明source_count=1，未满足该项。 |
| PRE-02 | 当前套餐 | 保存实际免费/付费状态和任务可用CU；无法得知月度剩余量时，只允许预检额度。 |
| PRE-03 | getLogs范围 | Alchemy RH 免费调用 inclusive span≤10；其他服务商按各自核实限制；用模拟返回和实际小额读取验证拆窗、上限、错误处理。 |
| PRE-04 | WS定价与过滤 | 精选地址/topic真实过滤生效；抓取计费相关原始响应大小；禁止把本地压缩大小当计费字节。 |
| PRE-05 | Feed 解析 | 至少100条可映射样本，验证sequence、tx哈希、真实L2块；测试L1 header块号误用会被拒绝。 |
| PRE-06 | 四品牌登记 | UniswapV3/V4、Fables、RamsesX均有验证状态；未知地址不得被默认启用。 |
| PRE-07 | 资源预报 | 平均/P95/P99速率、7日磁盘与CU投影；相对硬上限有明确余量。 |
| PRE-08 | 成本出口 | 免费满足则READY_FREE_SCOPED；不足则标出完整目标与预算差，不能静默改成付费。 |

预检样本不足可输出 BLOCKED。不得先跑满7日后才发现接错链或全程模型费用为0。

## D. 状态与适配器正确性

| ID | 用例 | 通过标准 |
|---|---|---|
| STA-01 | Pool身份去重 | 两个品牌引用同一V4 poolId时只计一个池；同manager不同poolId不误合并。 |
| STA-02 | Token身份 | 同名不同地址不合并；USDG/USDC不等价；native ETH/WETH显式转换。 |
| STA-03 | 一致快照 | 所有字段绑定同一blockHash；并发读取跨块时拒绝拼接。 |
| STA-04 | V3变化 | Mint/Burn/Swap跨tick、零净liquidity但非零gross等边界处理与固定参考实现一致。 |
| STA-05 | 未知tick | 规模穿出已加载范围时返回STATE_RANGE_INCOMPLETE，不返回假利润。 |
| STA-06 | V4 Hook | before/afterSwap、自定义delta、动态费、时间依赖测试；未建模项返回UNSUPPORTED。 |
| STA-07 | Ramses版本 | 实际代码指纹与adapter匹配；不能因为ABI相似就按标准V3费率执行。 |
| STA-08 | 失败交易 | Feed中出现但receipt失败的交易不产生池状态变化。 |
| STA-09 | 路由内调用 | 外层to不为pool的真实路由，仍能通过完整日志识别；未知调用不假定无影响。 |
| STA-10 | 缺口 | 注入丢帧、丢log页、WS断线后，受影响范围停止A样本；补齐前不能推进complete watermark。 |
| STA-11 | 重组 | 替换块哈希后回滚状态、撤销相关样本、重算到新canonical前缀；保留撤销记录。 |
| STA-12 | 精确整数 | 所有原始资产金额使用整数；导出JSON用十进制字符串；禁止float64决定盈利符号。 |
| STA-13 | 完整路径 | 每次swap更新后续腿实际状态；回调、权限、余额和费用全部验证。 |
| STA-14 | Gas防重计 | RPC已含L1费用时不再加；本地只算L2时不会漏L1；未知返回COST_UNKNOWN。 |

**匹配要求**：标准、可支持 adapter 的固定整数样本必须与对应合约/可靠原生实现逐项一致；不能用“误差小于1%”容忍足以吃掉套利的小误差。独立完整调用抽样目标至少200个，其中包含正/负/回滚与跨tick；若真实正例不足，用独立合成fixture测试，不把合成fixture加入市场样本。

全部已提升至 E/A 的样本应有完整验证回执。允许Q数量很大、E/A很小；不允许用少量E样本替所有Q背书。

## E. 时间语义和曲线验证

| ID | 故障/对照 | 通过标准 |
|---|---|---|
| TIM-01 | 故意把receipt延后3秒 | C曲线的决策时间同步延后；R曲线仍可事后对齐，但不变成当时可知。 |
| TIM-02 | 50ms内没有完整状态 | 返回时间分辨率/状态覆盖限制；不插值，不复制旧正利润标为新观测。 |
| TIM-03 | 同帧多块/多交易 | 保存coalesced标记；不能给同帧每笔交易编造不同本地抵达时间。 |
| TIM-04 | 块内中间价差 | 后到探测器不能把已发布块的中间prefix标为可插入机会。 |
| TIM-05 | 固定路线规模 | h=1000ms 不得用该时点的最优规模替换t0规模；另做的oracle-optimal曲线单列。 |
| TIM-06 | 无新事件vs未收到 | 用complete watermark判断，不能把未收到变化当作没有变化。 |
| TIM-07 | 校时漂移/重启 | clock domain变化被识别；跨机偏差不满足精度要求时不给毫秒领先结论。 |
| TIM-08 | 价差负后又正 | pointwise survival 与 continuous survival 数值不同且说明删失。 |
| TIM-09 | RPC补历史 | 只更新economic history，不改写原始knowledge time。 |
| TIM-10 | source lag | RTT、Feed传播、RPC索引滞后、计算延迟、假设发送延迟分别记录。 |
| TIM-11 | 禁止同块双成交采样偏差 | 以含完整水位的沿用状态为主口径；"同块双成交"子集只能作为对照，并报告两者的差异。禁止系统性漏掉单侧成交引起的停滞错位（依据八审 D-06）。 |

t0基线和5个延迟horizon必须全部出现在报告schema中，但 `null+reason` 是合法且必要的结果。未知比例高意味着该目标未被验证，不能通过“成功生成图片”验收。

建议关键本地测量抖动 p99≤10ms 才讨论50ms曲线的仪器精度；实际链事件粒度和Feed批次仍需另外判断。这是目标而非主机保证。若不达标，工程可交付，50ms研究项为LIMITED。

## F. 资金复用与盈利误计测试

| ID | 用例 | 通过标准 |
|---|---|---|
| CAP-01 | 同一报价重复100次 | 只产生一个episode，不产生100笔盈利。 |
| CAP-02 | 两机会同时各需500、本金500 | 最多调度一个；另一条标capital_conflict，不重复资金。 |
| CAP-03 | 多条路径共享池 | 相互排斥；所选交易影响到共享liquidity domain。 |
| CAP-04 | 资金锁定 | 请求已排队/未收到回执期间资金不被再次使用；lock time不为0。 |
| CAP-05 | 反事实影响 | 忽略自身成交影响的累计收益只能叫调度情景；不得输出live/exact PnL标签。 |
| CAP-06 | 成本未知 | 费用未知不取0；净收益下界/主策略结果为空或被拦截。 |
| CAP-07 | 两个稳定币实验 | 两本what-if账独立，不加总为一笔资本创造的总收益。 |
| CAP-08 | 周转定义 | 一圈500→X→500计500的周转，不把每条腿加成1000/1500；等待时间进入壁钟ROI。 |
| CAP-09 | 高胜率伪证据 | 报价为正率不被赋为纳入概率；p场景带assumption标记。 |
| CAP-10 | 失败gas | 非纳入、执行回滚、模拟拒绝分别处理，不能全部免费或全部按成功成本。 |

结果要能逐项解释 `candidate count → episodes → E/A count → selected schedule → net scenarios` 的差值，而不是只给一个总利润。

## G. 运行稳定性和7日数据质量

正式研究默认目标：

- 观察跨度为604800秒，覆盖空闲、夜间和失败时段；有效时间与壁钟分列。
- 目标数据连接可用率≥99%，但未知/掉线区间全部记录；可用率只是研究门槛，不是官方SLA。
- 对冻结的可支持池，**所有被计入E/A结论的样本**依赖完整率100%；相关过滤器观察窗口完成比例目标≥99%。
- 100% 原始机会引用能找到状态/配置/代码/来源回执；离线重放不得再调用外网。
- 重放相同输入，规范化经济输出hash一致。运行耗时/报告生成时间等非确定性字段从hash中排除并保留原记录。
- 无OOM、无因无界队列造成的静默丢失；磁盘剩余<20%预警、<10%停止扩展、<5%封存退出。
- 被覆盖与未覆盖的池、时间、adapter、费用项均有显式分母。
- **G-THR 追链速硬门槛**：持续采集吞吐 ≥ 目标范围产生速率 × 1.3，并在 15 分钟窗口内证明积压不增长；否则该范围不得启动 24h 或 7 天运行（依据八审 D-10）。

正式修复或变更池范围创建新segment，最后报告不能将分段拼为一个全程冻结实验。7日未结束或提前停止时报告PARTIAL，不自动补足或延长。

## H. RPC与费用验收

- 本地所有请求及WS响应均经计量入口；缓存命中不伪造RPC成功记录。
- 用单元测试验证 CU 算式、免费10块边界、batch逐项、字节计费、CUP独立调度。
- 批读被拆成N页时费用增加N倍且预测更新；发现正文截断不得标complete。
- 429计入失败率，退避成功不能抹去此前失败；不通过换IP/多key绕限额。
- provider实际可见用量与本地估算对账；有不明收费差额时回报 `USAGE_RECONCILIATION_LIMITED`，保留安全余量。
- FREE_MULTIPROVIDER_BOUNDED 实际任务不超可用免费额度；CAPPED_PROVIDER必须有授权记录且不超独立费用/CU上限。
- 截止后取消属于本任务的订阅/进程，不影响现有服务，不继续付费监控。

## I. 经济结论与研究门槛

只有获得足够的有效样本，才可讨论统计稳定性。建议将“至少100个去重episode、分布于至少3个自然日、关键成本有证据、范围具代表性”作为**升级更精细研究的筛选门槛**，不是正EV证明，更不是100次就有高概率长期赚钱。

输出按天/池冲突域聚类的统计，不把同一鲸鱼后的20条路线当20个独立样本。7个日簇太少时，置信区间和外推可信度必须明确受限。样本不足不调参数补赢单。

经济等级：

| 状态 | 含义 |
|---|---|
| NOT_EVALUATED | 尚未运行或模型未就绪 |
| INSUFFICIENT_EVIDENCE | 数据/费用/时间/调用可执行性不足 |
| NO_EDGE_IN_OBSERVED_SCOPE | 仅在被观察、被支持的范围内未找到满足门槛的净价差 |
| STRUCTURAL_EDGE_ONLY | 事后完整状态有价差，未证明当前数据入口能及时获取/行动 |
| CONDITIONAL_CANDIDATE | 固定范围内完整模拟与真实可见性合格，值得独立执行研究；无纳入保证 |

本研究不会输出 `LIVE_PROFIT_VERIFIED`。即使所有工程项PASS且条件价差很高，也不自动解锁LIVE。

- **I-RESIDUAL 残余机会外推**：必须报告残余机会（`residual_after_incumbent` = 影子机会 − 在位者捕获，按时延分位），否则最高经济结论只能评为 `STRUCTURAL_EDGE_ONLY`（依据八审 D-03）。新增预注册决策门判定（`NO_ROOM_FOR_NEW_ENTRANT` / `NOT_REACHABLE`）。

## J. 最终验收表与交付

最终JSON各维度独立给PASS/LIMITED/FAIL/NOT_RUN，并带 `artifact_paths`、`coverage_denominator_known`、`unknown_fraction`、`source_profile`、`actual_run_seconds`、`outbound_write_count`、`live_pnl=null`。通过验收要求写入计数为0；若实际发生写入，必须如实记录非零计数并判为FAIL_SAFETY，不能为了满足不变量篡改为0。

整体结论建议：

- `DELIVERED_NOT_RUN`：代码/文档/测试交付，但没做168小时实测。
- `PASS_RESEARCH_NO_EDGE`：工程与范围质量合格，未见该范围满足门槛的机会。
- `PASS_RESEARCH_CANDIDATE`：找到可进一步检验的条件候选；非稳定盈利。
- `LIMITED_COVERAGE_OR_TIMING`：交付有价值但无法覆盖全目标。
- `STOPPED_BUDGET` / `STOPPED_STORAGE`：按门禁正常停止，未完成完整观察。
- `FAIL_SAFETY` / `FAIL_ENGINEERING`：实现或隔离失败。

必须交付源代码commit/分支、锁文件、真实测试log、预检回执、运行manifest、数据hash、方法说明、逐池覆盖、每个horizon的缺失原因、可离线重算入口。不得只有截图、APR、一个summary.json或“全部PASS”口述。


---

## K. 多RPC新增验收矩阵（全部是目标测试，不是本包已通过清单）

| ID | 注入/场景 | 通过标准 |
|---|---|---|
| MRP-01 | 同Alchemy账户两个Key | 只生成一个quota余额，两次调用共同扣减；不能复制30M |
| MRP-02 | Alchemy CU与dRPC CU | 原生单位并列；禁止相加显示“总CU” |
| MRP-03 | 账户账期内重启/换run_id | 已花/已预留不归零，数据库约束拒绝超支 |
| MRP-04 | 预留后进程崩溃 | 该请求保持uncertain/保守占用；不自动退款 |
| MRP-05 | 同一账户并发争最后额度 | 总预留不超过余额；至少一个请求在发出前被拒绝 |
| MRP-06 | 429及Retry-After | 秒数和HTTP-date均识别；同限流域全部冷却；不同合法源按自己限制选择 |
| MRP-07 | 401/403 | 禁用授权失败源；不创建账号/换IP规避 |
| MRP-08 | 三家都缺少Archive/Trace | 返回CAPABILITY_MISSING，而非latest或伪造0费用 |
| MRP-09 | API200但block参数被忽略 | 非零历史控制样本发现差异，能力不得VERIFIED |
| MRP-10 | A/B/C在不同块 | 一次SnapshotSession拒绝混用；同height不同hash同样拒绝 |
| MRP-11 | 无EIP-1898支持 | 明确较弱方案或BLOCKED，不能默默用latest |
| MRP-12 | 同哈希、不同from/hookData | cache key不同；不共用报价 |
| MRP-13 | VERIFY请求命中共享缓存 | 禁止拿同一响应作独立验证；必须真实第二来源 |
| MRP-14 | 两品牌同底层节点 | failure domain相同/unknown，不满足独立核验 |
| MRP-15 | 2对1区块哈希冲突 | 不用多数票自动宣称canonical，降级且保留冲突证据 |
| MRP-16 | 每条路径5个horizon | 复用状态，不出现5倍×路径的远程重复请求 |
| MRP-17 | WS切源与回填 | 黏性、重复日志去重、缺口修复；C时间不回填 |
| MRP-18 | 正好10,000条日志/正文截断 | 不能默认完整；拆窗/对照并对极密单块单独分地址/topic |
| MRP-19 | 账户外部应用消耗 | 余额对账并保留安全余量；本地估算不冒充账单 |
| MRP-20 | 订阅预算接近上限 | 预留在途、关闭低优先级；不能超限后宣称硬封顶 |
| MRP-21 | 多次错误重试 | 每次尝试单独计费与计错；3次上限不因fallback重置 |
| MRP-22 | 缓存历史样本再次读取 | observed_at保留，served_at单列，不把旧数据刷新成新 |
| MRP-23 | 服务商/套餐能力变化 | 过期/降级能力立即不再产生E/A；配置新segment |
| MRP-24 | 真实配额未知 | 仅有界P0，拒绝168h正式READY |
| MRP-25 | 全源不可用 | 记录数据盲区，停止经济计量；不改成“无机会” |
| MRP-26 | 所有Key都已够用但方法受限 | 报能力缺口，不建议机械增加Key数量 |

## L. Rust、数据库与面板新增验收

| ID | 检查 | 通过标准 |
|---|---|---|
| ENG-01 | Rust构建 | 真实cargo check/test/clippy日志；toolchain与Cargo.lock冻结；非口述 |
| ENG-02 | 依赖安全 | cargo audit/deny等有真实回执；失败/未跑分开；不带签名库或钱包代码 |
| ENG-03 | SQL迁移 | 空库/已有库均正确，不重置quota；拒绝负预算/假live_pnl |
| ENG-04 | SQLite补丁 | SELECT sqlite_version实际库满足修复门禁；正式运行不使用受影响版本 |
| ENG-05 | WAL与断电恢复 | 单writer/检查点、busy/full/crash恢复测试；不在网络FS上运行 |
| ENG-06 | 原始金额 | U256/十进制字符串端到端；浏览器不将整数转浮点决定PnL |
| ENG-07 | 队列与热点 | 有界队列；CPU模拟与RPC协程分离；背压/丢失显式落盘 |
| ENG-08 | 密钥脱敏 | URL路径/query/header/HTTP错误/配置Debug均无秘密；只输出alias |
| ENG-09 | 外部HTTP唯一出口 | 只有transport构造Client；禁止adapter/UI直接访问RPC；重定向受控 |
| ENG-10 | 未实现模块 | 返回UNSUPPORTED/非零退出；不得返回空成功或合成正利润 |
| UI-01 | 演示/真实隔离 | DEMO全页水印；真实断线不切演示；demo不进入市场库 |
| UI-02 | 空数据 | 每项null显示未知+原因；live_pnl永远null；没有样本不显示0美元收益 |
| UI-03 | R/C图 | 分开，固定路线/投入；未知断线，禁止线性补点 |
| UI-04 | 账户/来源 | 同账户Key归组；原生单位、账期、配额来源、cooldown均可见 |
| UI-05 | 数据覆盖 | 分母未知不能100%；被预算裁剪池和缺口可查询 |
| UI-06 | 资金调度 | episode去重、单资本冲突、锁定时间与空闲时间分列 |
| UI-07 | 刷新 | 只读本地数据；刷新100次不会产生一次RPC调用 |
| UI-08 | 权限 | 默认loopback，无交易/充值/调阈值API；公网需单独鉴权配置 |
| UI-09 | 恶意metadata | 只用textContent/安全编码，不执行HTML/脚本，不跳转任意URL |
| UI-10 | 页面与证据 | 显示run/segment/source数据类型；样本能追溯状态和原始回执 |
| PKG-01 | 骨架交付边界 | 实施矩阵与文件一致；Rust未编译必须标NOT_RUN |
| PKG-02 | 离线校验 | JSON/YAML/TOML、SQL约束、预算工具、引用路径、JS语法可检查 |
| PKG-03 | 7天边界 | Demo和预检不占正式168h，退出状态不冒充MARKET_7D_COMPLETE |
| PKG-04 | 外部请求与旁路禁止 | 仓库内 tools/ 脚本禁止绕过 Rust transport 与 store；若出现 urlopen/requests 等且写入 data/observation 即判 FAIL（依据八审 D-09）。 |

注意：本包附带的Rust测试是实现片段验证，不覆盖全部上述验收。P0只有链身份检查不能满足PRE-01至08；完整正式采集必须另行实现。Rust构建未执行时，不得标ENG-01=PASS。
