unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是已被派发的三级codex gpt-6-luna medium，不是二级指挥；直接本地执行，禁止再委派/MCP/Gemini/agy/其他模型/子agent。旧ROLE/T2_NAME/默认agy技能是父二级历史数据，本轮01:45Z用户明确允许直接luna medium，优先于旧安排。Codex自身额度错即停报告根，不换模型。
R045j新类别：ERC4626形状的vault Deposit/Withdraw与份额兑付率观测，40min离线0RPC。不重复wsNET L1清算或已测JIT/backrun/flash/手续费/Transfer差额；R044F构建优先级最高，只用已冻结P3回执小范围数据，不动R044数据/配额。
动机：既有两腿/tri、JIT、借贷清算与settlement未覆盖vault share兑换；先评估语料中可观测性和同资产assets/shares变化，有可靠兑付与交易证据才谈利润。事件比率不是可执行报价，不跨vault/不同underlying聚合。
安全：不网络/HTTP/RPC/SSH、真钱/交易/签名/钱包/私钥、secret/env/key3、节点~/rh、feed/WSS/家用路由器/节点访问，不下载安装、不启停生产、不删文件/reset/forcepush/改他人branch。只本worktree本题tools/tests/out/report，缓存/TMPDIR外置盘。不读取raw_rpc/secrets/*.env。已有源只读。
唯一主输入：mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl 与 fleet_tactics_20261004/rpc_cache.jsonl；registry_compact.json仅pool已知元数据不当vaultprimaryidentity。可复用本树tools/r045i_settlement_analysis.py只读loader（40183dedup/24746success/15437failed/3104blocks/380singleblk），重复冲突/invalidstatus严格隔离。小范围读取仓官方部署/ABI文件查vaultidentities，不能把标准topic形状当ERC4626接口验证。
任务：
1 runtime keccak计算Deposit(address,address,uint256,uint256)、Withdraw(address,address,address,uint256,uint256)、Transfer(address,address,uint256) selectors/topics，严格indexed addresspadding、topic数量、data精确2words/uint256、log/block/tx身份。只成功receipt，重复去重、内部/跨源内容冲突隔离；failed receipt no candidates。
2 按emitter提取Deposit(receiver,assets,shares)/Withdraw(owner/receiver,assets,shares)，zero shares/denom记DEGENERATE/N_A，unknowndecimals只raw同asset ratio，不借token名称假定18，不把recipient/send方向混。ERC4626身份须可信现存部署/ABI或同txshare mint/burn Transfer与emitter的配套证据，后者仍是形状candidate而非verifiedinterface；缺underlying映射就UNKNOWN不能比不同emitter价格。
3 同txshare mint/burn与receiver/owner匹配以净assets/shares原单位记录，不双计Deposit+Transfer；缺assettoken身份不能断言真实underlying现金流，缺Transfer不填0。观测同vault连续有效事件的assets/shares变化，block缺口/先后ambiguity/cooldown不得线性插值。采样连续receipt blocks不代表全链连续。赎回正差额仅候选需要closedasset+actor+gas同资产证据才能经济sample，未证全部UNKNOWN。
4 筛选同tx Deposit/Withdraw并真实actor一致/同资产闭环的候选；明显LP/借贷同名topic无法判vault标UNKNOWN。交易from/to需receipt与相关Transfer明确对应；全trace/native缺失明示，不创造套利标签。不要因两个event比率不同就称无风险价格套利。
5 给coverage(unique receipts/blocks/ranges/gaps/malformed/conflicts)、unique candidatevaults/events/actors、ratepair对数、verifiedcashflow/经济样本n。同资产毛利与gas分开，无price不算USD、不日化；0事件只意味着冻结样本没见标准形状，不能放弃整个RH类别。三档推进/待命/放弃由判据实际变量，足够可达净利证据才推进，覆盖不足保持待命UNKNOWN。
交tools/r045j_vault_analysis.py、tests/test_r045j_vault_analysis.py、ops/t2/liq/REPORT-R045j.md≤30行；out/r045j/data真实JSON/CSV、source/artifactSHAs/summary/manifest/gaps/commands实际stdout。报告全部数字由summary生成，禁止真结果被fake test覆盖。必要反例真实pipeline：unknownunderlying不确认套利、missingTransfer不能零现金流、zero shares退化、failed/conflictingreceipt排除、topicpadding/truncated/overlong非法、Deposit/Transfer双计排除。3原始case不足全列+DEGENERATE，不造hash或模板收益。
40min到期交已证统计/缺证表，commit本题files gitstatus，退出，守护通知根；禁止自开下一项或notify一级。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

