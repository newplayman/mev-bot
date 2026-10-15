[ESCALATE] T233：裁A有界驱动完成；v1日志0/100、条件预言机日志100/100，完整映射资格UNKNOWN

2026-10-15T17:18:29.073030+00:00。按一级17:14裁A，二级自写固定驱动 fetch_api.py（23行）+audit.py（65行），未开agent、不改业务/服务/钱包，不用付费/key2。新增免费Morpho API恰2次、新RPC0、CU0/$0，显式Mozilla/5.0，2请求发出间隔25.826751s。请求/响应/raw SHA落盘；没有重置任何原账。

**样本补齐**：第一请求first200/skip0实际200条；第二请求限定起点至第100条所在同秒末端first1000，count=countTotal=116、唯一116。按(block,txIndex,logIndex)取前100；100/100逐一核已取Morpho原始Liquidate的txhash/位置/market/borrower。与原T231缺5/多5，纠正后与旧C107链序前100差0。严格窗口[15:00,18:00) UTC。相关API原文SHA：api1 817ca904457b7cec3cedc9ab0588400caab69510230283b0618ab34be41fb15a；api2 85e72562f26efb61a9c36a33b803125caea42e2929a7b49816b080cc62dbf2be。

**实际分母与结果**：
- v1：完整[L−3,L]已取Morpho日志，按批准四事件ABI/主体topic（Borrow、WithdrawCollateral取2，Repay、SupplyCollateral取3），排Liquidate、removed、晚于清算日志；可判100、命中0，日志召回0%。
- (a)条件口径：8市场/四feed getter均解原call（含零feed），非零proxy→aggregator两端块值核原件，123份原call SHA全对。条件于该列映射在候选时有效：100/100存在同市场依赖aggregator的AnswerUpdated，且tx/log严格早于清算。最近更新lag块分布：0块12、1块14、2块72、3块2。条件日志命中率100%，不是HF<1、可发送或盈利/触发因果证明。
- 完整口径：8市场均缺BASE/QUOTE_VAULT原调用，区间中间proxy状态也未由起末相同证明。保留UNKNOWN100、完整可判分母0，DEGENERATE；最终召回率null，不把UNKNOWN当0%或100%。首100样本本身不代表全波/全部241市场。

3纯反例实际3/3：异aggregator、同块清算后更新、borrower错topic不能计命中。未为此添加生产测试/新请求。原T231 ledger只证API2+freeRPC26，额外探测请求仍UNKNOWN；本轮严格2请求账齐。

**交一级抽核≥3 raw的入口**（均在SAMPLES.json内引用API/Morpho清算原log/market→四feed→proxy原call/AnswerUpdated原log与SHA）：

| rank | 清算block/txIndex/logIndex | market | 先行AnswerUpdated位置 |
|---|---|---|---|
| 1 | 52341233/338/997 | 0xe458a501c1103ca3b256f2bcb45d223263fb34b6349d82675494ce3a94ce1327 | 52341232/33/60 |
| 3 | 52341380/71/20 | 0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109 | 52341378/355/588 |
| 5 | 52341468/964/1517 | 0xd7520ad198b497b6eb75bc690268f4597630dbc12e305e9d4105843bab36e41d | 52341467/743/1732 |

审阅包 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-t233-root-bounded-gcdj6248。核心 RESULT.json / SELECTED.json / mapping_audit.json / per_liquidation_corrected.jsonl / SAMPLES.json / COUNTERS.json / MANIFEST.json。MANIFEST列驱动与结果SHA，禁删AST调用0；ROOT三条旧raw样本也保留。

请一级按17:14裁A抽核后，裁定是否接受“条件日志覆盖≥70%”足以进入(a)新范围设计，或需另批免费vault/历史配置补证；本线不把完整UNKNOWN自行转PASS、不实施替代T226、不启observer/sender/LIVE。T226 A保持SUPERSEDED，生产与日/月帽均不动。
