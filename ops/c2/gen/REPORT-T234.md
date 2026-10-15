[ESCALATE] T234：(a)新范围+两份用户批准原文已就绪，交一级终审

2026-10-15T17:41:49.557258+00:00。接17:26令后约15分钟交付（早于18:26Z时限）。仅本线起草/本地源码核实/静态官方文档/成本算术，0链RPC/0paid/0WS/0agent/未动业务或生产。

审阅顺序：
1. `ops/c2/gen/SCHEME-A-SCOPE-T234-CN.md`：替代SUPERSEDED T226 A。逐市场四feed+vault/sample/scale/epoch核、B AnswerUpdated→≤B−1快照及变更→B价HF、B/B+1当前报价、保Morpho动仓类、按类型严格的aggregator∪Morpho身份、异步只清算tx receipt。vault缺证UNKNOWN不进LIVE准入，不把T233条件100%当HF/可发送。
2. `ops/c2/gen/SCHEME-A-USER-AUTH-DRAFT-T234-CN.md`：用户总范围原文（未批），含gen/S0作者agy全high、两类key资格码t2、实现/离线和拟一次无key只读验证的具体边界；后者200免费RPC+2 API/30min是**待用户批准预算**，当前不使用，非paid/启动许可。
3. `ops/c2/gen/S1-SCHEME-A-T2-CODE-AUTH-DRAFT-T234-CN.md`：用户本人贴t2-c112的只写码原文；sender+fresh gate+S0 closed_state资格，基线d2b8d96f3/f6cd/aacd；不向t2发开批指令，不读key/真实签发。
4. 成本`SCHEME-A-COST-MODEL-T234.json`、复算脚本`scheme_a_t234_cost.py`、文件SHA `SCHEME-A-APPROVAL-MANIFEST-T234.json`。

本稿主动解决两处接口障碍（未暗中扩现有许可）：①S0原frame==signal块使sealed机会可能永无真实引用，closed_state资格适配列入t2钱码范围，保真实H/观察帧与引用闸，不伪造排位；②官方当前文档明确public RPC HTTP-only，不能承诺免费RPC WS。免费head目标优先已有已批连接本地fanout，未获/不满足sealed证明则按现有已计价paid head回退，新feed连接仍先报一级。对应来源链接在正文。

行数按职责估算：gen/非签名S0七文件440–720，t2三文件160–280，合计600–1000业务行/测试另计300–500；无生产启动器/合约/签名函数或四paid冻结模块改动。H/B/S/N明确分离，原3/6/30、deadline/STOP/F-R1/F-R2/资金和费用/P7全保。

成本实际从冻结paid module AST核出原方法帽：eth_call51790/head21600/logs21610，共95000 attempts×20=1.9M CU=$0.57，不涨帽；免费WS可用条件下其余方法满帽1.468M/$0.4404。receipt不能加paid方法，公共队列**全部物理请求**≤80/h+controller≤120/h=observer200/h；现全机1rps/2400h仍共用。新增调用占原8541 eth_call/10logs余量，满额即UNKNOWN/停。月10/余额2不改，明确不保证连续满月，也不引用旧余额作现值。

验收沿分级：非作者high、C raw≥3、B真实只读预飞，不加回65min或3自然机会；拒例不签/不发。两轮上限，spec要求直接执行不只交计划；所有agy从本轮起high。本文是设计/审批草案，当前尚无用户实施批准，不派写/不连接feed/不运行/不烧paid。请一级审后转用户本人，未获原话不让t2开写。
