# R9.1 相对 R7（USER-AUTH-FINAL.txt）差异对照说明

本文档逐条列出 `USER-AUTH-R9-DRAFT.txt` 相对 `USER-AUTH-FINAL.txt`（R7，SHA256 `7d241507a03179e2c65a6c8e317c24fef7f2d592f7dc484196144e5cf4ce4ae6`）的全部差异。

---

## 一、差异对照表

| # | 改动项 | 旧文表述（R7 原句片段） | 新文表述（R9 原句片段） | 类别 | 依据章节 |
|---|---|---|---|---|---|
| 1 | 判据替换（D′ 差分与模拟断言） | 第 1 段：`仅经审可执行普通池与已证明满足生产税闸的代币`；前置 5：依赖旧“逐候选全额余额归因证据包（FULL_SWAP_BALANCE_ATTRIBUTION）”与 `实时候选通道（v3.1e最小项）重启批准记录` | 前置 5：`生产税闸废除旧“逐候选全额余额归因证据包（FULL_SWAP_BALANCE_ATTRIBUTION）”判据，改为以下两段并列、缺一不可的真实判据：(a) 按代币静态零税证明：首轮白名单内每个代币都必须有一份经一级裁决PASS的零税证明，满足：固定锚定块（90681149/0x567af3d）上的eth_getCode身份锚定（记录runtime字节长度、sha256、keccak256，含逐字JSON-RPC请求与响应）；代理闭包完整（EIP-1967/EIP-1167解析；DELEGATECALL目标不能静态解析的代币不得入白名单，例如beacon代理；EIP-1967、OZ legacy、EIP-1822三个实现槽全零才判直接合约，非零则递归到实现合约直到实现槽为零；最终实现与直接合约的代理槽全零且全合约DELEGATECALL计数为0闭包封口）；transfer/transferFrom/balanceOf/totalSupply选择器齐备；采用D′差分转账模拟，在固定锚定块上以eth_simulateV1做balanceOf→transfer→balanceOf差分，同一个blockStateCalls内按序执行balanceOf(H)、balanceOf(R)、transfer(R, X)、balanceOf(H)、balanceOf(R)，无任何stateOverrides或blockOverrides，断言transfer执行成功，在三档金额（1、1e12、持币方余额一半）下池→EOA精确（转出方减少量与接收方增加量均恰好等于转账额X、且该代币发出的标准Transfer日志恰好一条其value等于X），外加两方向（池→我方合约0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE、我方合约→池）精确；全合约常量扫描辅助确认；transferFrom未直接测量、不得伪造授权额（allowance为0时记为ALLOWANCE_UNAVAILABLE，不得用stateOverrides伪造授权额，以transfer档位结论为准并在原件中如实标注）；证明有效性绑定在代码keccak256上，每笔签前由eth_getCode比对复核，EIP-1967代理另以eth_getStorageAt比对实现槽，不符即拒不签不发。(b) 逐候选eth_simulateV1真实断言：每笔候选在签前必须对该候选的观测区块真打一次eth_simulateV1，锚点为该观测区块号本身（十六进制字符串，不得用latest、pending或N+1），请求无任何stateOverrides或blockOverrides，一个blockStateCall内恰好一个调用且from为owner、to为已部署合约、value为0、data为收紧后calldata；只采信响应中真实存在的字段：返回数组长度为1、响应中parentHash等于观测块哈希且number等于观测块号+1、调用数为1、status为成功（0x1）、returnData必须为0x；由本合约发出的ArbExecutedN日志恰好一条，其第1字=腿数、第2字=amount_in、第3字（净利）≥链上minProfit；签前只模拟一次（最终交易形状确定之后、签名之前）；任一项不满足即拒不签不发；不要求逐转账before/after余额与闪电贷出借方余额不变（节点不返回这些字段）。两段分工与限制：(a)证明代币不吃掉利润，(b)证明该路线在那个区块的真实状态下确实能执行且净利为正，两者不可互相顶替；eth_simulateV1在区块N末态成功不等于我们的交易在下一个区块仍会成功，它只排除“报价本身是假的”，不排除竞争失败，竞争失败由链上minProfit地板与status0熔断承担。风险项如实确认：代币代码升级即失效（由每笔签前eth_getCode keccak比对与EIP-1967实现槽比对兜底，不符即拒）；transferFrom未直接测量（不得伪造授权额，以transfer档位结论为准）；本裁决不覆盖管理员权限类风险（不证明代币没有暂停/黑名单/所有者铸销等管理员权限，该类风险由单笔gas上限、日帽与status0熔断承担，不由税闸承担）；两方向补测覆盖池与我方合约两方向，对其它未测池单独收税由(b)逐候选净利事件断言兜底。` | 【判据替换】 | 旧 spec 第一节；RULING.md 修订 1.3、2.1、2.4、修订 3；CHANGE-SPEC-B §3.2、§7、§8；Fable CHALLENGE.md B2、S1、S2 |
| 2 | 白名单收窄与代码哈希钉死 | 第 1 段未列具体名单，仅提：`仅纯V3路线（所有腿venue=3）、仅经审可执行普通池与已证明满足生产税闸的代币` | 新增第 2 段：`首轮白名单：代币固定且仅限恰好九个（本轮内不得扩充）：0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73、0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168、0x2E8c31162b855A2ffa90F6F8634643Ad6F111e18、0x813D909Bec3d16C10a6e1E5e0a6725C332F735ba、0x39dBED3a2bd333467115dE45665cC57F813C4571、0x15f3385625D7e364C5a6216FBbceadf10fa90e7d、0x020bfC650A365f8BB26819deAAbF3E21291018b4、0xc6911796042b15d7Fa4F6CDe69e245DdCd3d9c31、0xAa07A0e9209e16aC99708C3EC70159c6eF3128A3。池固定且仅限恰好四十三个，全部V3（approved_v3_pools，逐字逐序严格一致）：0x0759985D218520B758d257D17C8b1e8050adf42C、0x153cd4CDAAa208C30cFFa65A8ca168c72eA3f4df、0x16679e2ac1A798865eCf1c1639e67693ddB1C220、0x18AB375aBB1891F998fB6E342613B339e8752486、0x1937215e6fa2F9F1cdD5192B623634bE38Af77Cc、0x1B619a121D6c5bFd10D149e7246Da3c838A66B48、0x2313416bEf5D09Dd71540B55CcaFe99c8CE07D7a、0x2F393B60eF0CFAf669af63284e5592DC3a657B73、0x34f73F488309208b8Cb6012EB47FfEb086ca1c2D、0x3a38147BEb45B2f7d510675b1fa7813a190F66a3、0x40521592C1698C730b85f2E0f3c1a59b33ae2F98、0x43781f7Ae77D99df3A52095c0b7d162828467A6e、0x46534760B24aBE79AafdD82d4a37681DEc311133、0x50E43b43A8ee1E07e0AC978e92aDfF7DFbfb88e7、0x51B6Ca77DEaE9f17c1D89EdFb301AE50053C57A5、0x52e65B17fB6E5BA00Ed806f37Afcd2DaA50271Ca、0x56000f3980200D0f39A9f2EEFd5233B2196B4445、0x61e1210D8826d9B83702A5C833BBB541eB67B9D6、0x6356d82a3d7B9223764339B5F50E7ED01641FB30、0x647bfD55CC873F3a4165064CF423D505D95289CD、0x6cA02248DBaCA0649f2279947639043f7eEe10C5、0x8132252bd65E7C03F7B57739E1DB1c58d6Ee792F、0x851d1B0342d2257a4172826b68221D2366C1c6B5、0x88A8E96E7785d378825e8B5D7FC0e6f62487061E、0x8C6A1726427e088575D39d6f0e2Ff6bD892b3FEa、0x92aAAF4A05bA9DB4DE829E4C273c0dba2E1D3D49、0x9990de5A2eadFa50112077dAE6630864d29ac309、0x9B050cb1F265094b0977160a2BD7dA8C9E529c3C、0x9cc8c4F6118419A27f113723F1DeA646685Be55F、0xA70fc67C9F69da90B63a0e4C05D229954574E313、0xb2a6aD51b3ea3CDc8D3508Cca147A43471382e53、0xC2eD0B7255182D216da1904DCA43919a14A80bDe、0xcF357BA92Ad61D4F3A9E865D859C8492344B6266、0xd42A491087a15E5afd51FEb3606066Cc152d2b09、0xD78480CAFEf722D75519e13B9f516e5704D0D659、0xd8d4383140295276815125fB1886cc3F5d6FBFe2、0xdab5DeEd00cD98f597f16215932224A83e7D62F3、0xDec74a2AfABD34aA6f268c5161D2E9e210ca7185、0xEd50bDeeA8aDC232f159486192a4157281D722ff、0xf2A0bE59AB76b96f957bd5E5b967F2B75e8dB269、0xF4D0171f995D576b972Aa982080eAf4dA456Cf9e、0xF896fD1E9076355F2F2d0A1F2dC1cD7b2acD18f6、0xFAE65eAa11943f45E83D5B45DC7A7C801C51bfB0。本轮内不得扩充；approved_v3_pools必须与sender配置完全相等，不得多也不得少；路线每条腿的池都必须在清单内；首轮仅纯V3（所有腿venue=3）；含V2腿的候选由解码器fail-closed在发送前拒绝、留原因、不计真实发送次数。代码哈希钉死集合为9代币+3实现（0xc6b81b429797e0f555440b70cd99e032d7ae947e、0x68184c449e1a8f34fa18d289737129fd27b66f8f、0x3be8b97fd0e713b5abe0649fa830223b6b4bc599）+43池共55个，每笔签前由eth_getCode计算keccak256与审定登记值严格比对，不符即拒不签不发。` | 【白名单】 | RULING.md 修订 3.2、3.4；whitelist-v3-9tokens.json |
| 3 | 自动运行结束时刻延至 R2 窗口末端 | `至20次提交开始、任一资金帽、熔断、STOP、2026-10-18T00:00:00Z中的最先到达条件即结束。` | `至20次提交开始、任一资金帽、熔断、STOP、2026-10-21T19:38:20Z中的最先到达条件即结束。` | 【放宽】 | Fable CHALLENGE.md B3①；T1M 指令。说明：自动运行子截止由 2026-10-18T00:00:00Z 延到 R2 窗口末端 2026-10-21T19:38:20Z；用户已于 2026-10-18 在 T1M 指令中亲自指定该时刻 |
| 4 | 影子引擎口径变更作为最小项 | 前置 1：`1. 最小v3.1e只增加完整公开未签calldata_hex与真实maxBlock/deadline/minProfit，搜索/报价/税闸/上限不变；冻结包、同字节预检与一级批准起跑齐，实盘机实时最新完整记录通道通过，非Mac滞后监护副本。任何重启必须一级批准。` | 前置 1：`1. 实时候选通道为影子包 g31f——与 v3.1e 同一二进制（sha256 8b4ee0279baadb4ee4fb8a4bbb701892123b1592b138992253dabed6fd8c1fd1），仅启动参数增加 --safety-margin-bps 6667 --min-profit-wei 10000000000000；其效果是候选门槛变为“毛利 − gas 费 − 毛利×6667/10000 > 1e13 wei”、写进 calldata 的链上 minProfit = gas 费 + 毛利×6667/10000（只升不降）；包清单 SHA256SUMS sha256 18aed70f1748f2f564cb8e7fd66eb483d8dd9134b2196a79361db1440b317662；一级批准记录 ops/c2/liq/reviews/T1M-SHADOW-G31F-CUTOVER-20261018T0622Z.json；搜索/税闸/上限不变；冻结包、同字节预检与一级批准起跑齐，实盘机实时最新完整记录通道通过，非Mac滞后监护副本。任何重启必须一级批准。` | 【口径收紧】 | Fable CHALLENGE.md B1、B3②；T1M-SHADOW-G31F-CUTOVER-20261018T0622Z.json。说明：影子候选门槛抬升且写进 calldata 的链上 minProfit 只升不降；sender 签前地板 `1.3×gas×min(maxFee,3×baseFee)+2e13` 未改 |
| 5 | RPC 只读方法白名单新增 eth_simulateV1 及构造约束 | R7 前置 5 及全篇未显式列出 JSON-RPC 模拟方法白名单与构造约束 | 前置 5 显式规定：`RPC只读方法白名单新增eth_simulateV1，构造约束：锚观测块号（十六进制字符串，不得latest/pending）、无stateOverrides/blockOverrides、一个blockStateCall内恰好一个call；以及签前读EIP-1967实现槽用eth_getStorageAt；不新增任何写方法。` | 【新增只读方法】 | Fable CHALLENGE.md B3③；CHANGE-SPEC-B §3.2、§4、§8.2 |
| 6 | 执行者改为用户本人亲手执行 | 自动运行段：`全部前置通过且用户本人已在t2-liq贴本原文后，我授权t2启动最终审定sender，按影子实时候选自动逐笔尝试；`；前置 5：`FINAL-BINDINGS以一级（T1J）提交到ART的“首轮批量逐SHA终审ACCEPT”记录为唯一绑定源。`；前置 5 自核：`t2启动前须：(1)(2)(3)` | 自动运行段：`全部前置通过且用户本人已在t2-liq贴本原文后，由我本人在t2-liq窗口亲手执行一级逐字交付的最终审定sender命令，按影子实时候选自动逐笔尝试；`；前置 5：`FINAL-BINDINGS以一级（T1M）提交到ART的“首轮批量逐SHA终审ACCEPT”记录为唯一绑定源。`；前置 5 自核：`我本人启动前按一级交付的逐字核验命令执行：(1)(2)(3)`（保留：任一失败即0发送；本段不授权二级签发） | 【执行主体变更】 | Fable CHALLENGE.md B3④ |
| 7 | POSTHOC 固定人口重钉为 24h run | 前置 2：`2. 最近20条样本固定人口/源SHA，至少14/20精确BOUND且真实合约eth_call成功；UNKNOWN/回滚保留20分母，真实gas/模拟净额另报，不当已赚。截断率<50%不再是本轮放行前置。` | 前置 2：`2. POSTHOC固定人口重钉为影子 run 20261017T045044Z 全部 191 条 would-send，journal sha256 7ef2f71ccb406f106c0595a5260873f441277bb2607ea3537f1d53984ed9ee39，样本 = journal 最后 20 行；至少14/20精确BOUND且真实合约eth_call成功；UNKNOWN/回滚保留20分母，真实gas/模拟净额另报，不当已赚。截断率<50%不再是本轮放行前置。` | 【人口重钉】 | Fable CHALLENGE.md B3⑤ |
| 8 | readonly 耗时中位与 p90 报出 | 前置 3：`实盘机同正式CLI readonly到签名前全路径PASS、key仅stat及既有安全引用` | 前置 3：`实盘机同正式CLI readonly到签名前全路径PASS（须报出每笔“候选块观测→签名完成”耗时的中位与 p90；本原文仍只允许 max_block_number 收紧为 N_obs+1，若需 N_obs+2 须用户另行明确）、key仅stat及既有安全引用` | 【前置加严】 | Fable CHALLENGE.md S3；CHANGE-SPEC-B §8.4 |
| 9 | 预期纯说明追加 | 次数段：`成功定义=canonical回执status1、符合ArbExecutedN身份/金额/链上minProfit、净利润扣实费后为正；模拟成功、status0早退或广播ACK均不算套利成功。` | 次数段追加：`成功定义=canonical回执status1、符合ArbExecutedN身份/金额/链上minProfit、净利润扣实费后为正；模拟成功、status0早退或广播ACK均不算套利成功。本轮目标是至少一笔 canonical status1 且扣实费净利为正；本轮总体按设计接近零和；连续 10 笔回滚熔断可能在出现首笔成功前结束本轮。` | 【纯说明】 | Fable CHALLENGE.md S5 |
| 10 | 终审更正核验主体改为用户本人 | `t2须采用最新一份并核SHA` | `我本人启动前须采用最新一份并核SHA` | 【执行主体变更】 | T1M 审 R9 意见；与第 6 条同源 |

---

## 二、放宽项清单

除下述第 3 条外无任何放宽项：

- **第 3 条【放宽】**：自动运行子截止由 `2026-10-18T00:00:00Z` 延到 R2 窗口末端 `2026-10-21T19:38:20Z`；用户已于 2026-10-18 在 T1M 指令中亲自指定该时刻。

---

## 三、照抄未改项清单

除上述 9 条改动外，R7 每一句照抄，数值、地址、哈希、窗口、次数帽、资金帽、余额底线、熔断阈值、扩展账本、nonce 记账、费用/minProfit、收尾等原值均完全未动：

| 项目 | R7 原值 | 说明 |
|---|---|---|
| R2 常设窗口 | 截至 `2026-10-21T19:38:20Z`，不延长、不重置累计 | 照抄未改 |
| chainId | `4663`（`0x1237`） | 照抄未改 |
| 发送 EOA | `0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a` | 照抄未改 |
| 目标已部署合约 | `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE` | 照抄未改 |
| runtime SHA256 | `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4` | 照抄未改 |
| 路由与 UA | 仅 `rh_official` 单路由，显式已审 UA，无重试、无替换、无回退 | 照抄未改 |
| 交易基础形状 | value=0、零本金闪电贷、2–4 腿闭合 WETH、首轮仅纯 V3（所有腿 venue=3） | 照抄未改 |
| 解码器 fail-closed | 含 V2 候选保持现解码器 fail-closed，在发送前拒绝并留原因，不计真实发送次数 | 照抄未改 |
| 探针笔数 | 本轮探针为 0 笔 | 照抄未改 |
| 次数帽 | 本轮仅最多 20 笔真实套利尝试，探针 0 笔；提交开始即计次数，UNKNOWN 也计，进程退出或跨 UTC 日不重置 | 照抄未改 |
| 成功定义 | canonical 回执 status1、符合 ArbExecutedN 身份/金额/链上 minProfit、净利润扣实费后为正 | 照抄未改 |
| 单套利 gas 最坏成本上限 | `≤ 100000000000000 wei`（1e14 wei） | 照抄未改 |
| UTC 日 gas 帽与执行上限 | 固定 `500000000000000 wei`（5e14 wei），执行上限取 `min(5e14, R2日帽1e15)` | 照抄未改 |
| 168h / R2 窗口累计 gas 上限 | `≤ 2000000000000000 wei`（2e15 wei），包括 CREATE、历次冒烟及所有已花实费，绝不清零 | 照抄未改 |
| 钱包余额底线 | `400000000000000 wei`（4e14 wei） | 照抄未改 |
| 扩展账本状态机 | 授权创建一次 `rh-arb-extension-ledger/v1 genesis`，绑定经核验的原生账本 SHA 与完整 attempt history；记录 reserve / signed / submit / settled / unknown / stop 事件；原 native 账本历史保留，不得另建空账本、替换旧账本或清除 UNKNOWN | 照抄未改 |
| 费用与 minProfit 约束 | maxFeePerGas ≤ 3×签前最新 baseFee；estimateGas 含 RH L1 成本；gas 真实实费 = gasUsed × effectiveGasPrice；链上 minProfit 不低于已审 gas 费用地板 + 原非零边际，禁止下调 minProfit 换通过 | 照抄未改 |
| calldata 收紧约束 | 原始 unsigned calldata 须与同事件 journal SHA/长度逐字 BOUND；签前仅将 max_block_number 收紧为当前观测 N_obs+1，deadline 若联动仅可收紧，其余字段逐项相同；原 BOUND 与变换后签名字节 SHA 分开入证 | 照抄未改 |
| 签前时效闸 | 候选真实构造时刻至签前的 300ms 闸与已审 canonical/head/nonce/费用闸保持，不用文件读取时刻冒新鲜 | 照抄未改 |
| 熔断：连续回滚次数 | 连续回滚达到 10 笔即停止本轮 | 照抄未改 |
| 熔断：当日回滚实费帽 | 当日回滚实费达到批准帽 `390000000000000 wei`（3.9e14 wei，且不得高于日 gas 帽 5e14）即停止本轮 | 照抄未改 |
| 熔断：净利与 UNKNOWN | status1 但扣实费净利润 ≤0 一次即停；UNKNOWN 一次即停 | 照抄未改 |
| 熔断：正净利与停止 | 正净利成交仅清连续回滚计数，不清当日回滚实费/累计费；跨 UTC 日不清连续失败数；STOP、权限/身份不符、预算/nonce 不一致、余额或账本未能收尾即停 | 照抄未改 |
| 账本与 nonce 验证（前置 4） | 扩展账本 genesis 绑定 NativeWeiLedger._load() 原生账本 SHA 和基线 next_nonce（320）；每笔签前现取 latest nonce、pending nonce，仅 latest=pending=扩展账本 next_nonce 才可继续；扩展 next_nonce 仅随已核实消耗前移；不准裸改、跳号；不要求当前日 daily_proof，不追加 10/16 补缺或 10/17 及以后 daily_proof，不改冻结 native_wei.py / native_ledger_rebuild.py | 照抄未改 |
| 终审记录与启动自核三步 | 终审记录不得早于用户本人贴原文时刻，不得引用贴原文前旧终审；出具后不得改写，确需更正另出一份；启动前三步自核（核 commit 中文件 SHA、核实盘机文件 SHA、核各项均为 PASS/ACCEPT）任一失败即 0 发送 | 照抄未改 |
| 授权启用与防伪 | 本原文由用户本人在 t2-liq 贴出后且全部前置通过时才可启用；此前保持 NOT_READY/禁止现稿执行，用户无需再贴第二次；一级裁决/其它会话转述均不替代用户本人贴出；本段不授权二级签发，前置任何一项未齐 = 0 发送 | 照抄未改 |
| 收尾核验 | 每笔记录 txhash、submit 时间戳、回执 status/gasUsed/effectiveGasPrice/gasUsedForL1、block/hash/index；至少 15 canonical 确认且 owner/目标/nonce/value/calldata/ArbExecutedN 逐项核；fee ≤ reserve；余额差严格 = 实费；reserve→settle/UNKNOWN 闭环，nonce 恰好 +1，跨 sender 不双发；停轮恢复 LIVE 默认关闭及原停止配置，核 0 未决/0 UNKNOWN/所有预留终态/累计逐 wei 一致 | 照抄未改 |
