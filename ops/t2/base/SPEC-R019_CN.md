# T010 / R019，唯一三级，2026-10-09T06:00Z截止

工作树`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T010`，分支`research/base/t010-pt-rlp`；只新增`tools/t010_*`、必要小测试、`ops/t2/base/REPORT-T010.md`。数据`/Volumes/My Passport/Local-Migrations/base-research-data/T-010/R019/`。报告首段≤5行，后文仅一个短结果表与证据路径/计数/SHA，不长正文。二级只一次关键diff和抽样验收，不二次循环；只此一条三级，其余Morpho/历史对象停止。

复用R016历史3224、T008全市场矩阵、T009183仓原始两页与4链核，不用已撤回T009 cap函数或其输出。列Base PT/RLP抵押市场（含近期0/非listed），marketId/真实coll与loan地址/oracle/LLTV、90/30天事件与清算者、已得延迟n/区间；名称假设不能当官方资产分类。只这些市场，先按当前非零实质仓规模排最多3市场、最多5仓代表，优先已知PT-USR与RLP-USDC，不全源重拉。

清算整数一律同块`eth_call`第三参数state override直接调用官方Morpho liquidate，输入seized或repaidShares任选合法已有仓字段，不手算cap。只模拟虚拟清算者账户：注入借款币balance/allowance需已验证storage布局或小额override balanceOf/allowance控制验证；不得盲猜slot/覆盖proxy管理slot。真实抵押/仓位/oracle/市场状态及SY赎回库存不override；不能改健康、价格或外部流动性制造盈利。EOA calldata为空无callback可先验证数额，随后兑换/偿还需证明连续同模拟状态，独立eth_call不会继承上一次清算所得余额。若用临时代码override组合只在eth_call里，不实际deploy/广播/签名。不触真钱/钱包/私钥/节点。公共池先试state override，方法真实不支持再Alchemy兜底，记录原因/ID；全程统一RpcPool限速和ledger。

PT已有正确ABI：expiry()/isExpired()/SY()/YT()；SY getTokensOut()/exchangeRate()/previewRedeem，当前已查到期PT-USR可预览到USR，但未查SY真实backing与USR->USDC。检查真实库存/输出资产，同链Pendle router或DEX的仓位规模报价（不能盲selector，不能错误coll/AERO）。RLP直接两档池此前Quoter失败，官方来源不可复核，Base即时解包路径仍unknown；仅官方源码/真实链接口可支持。禁止桥或Ethereum赎回套Base。净额扣实际/模拟费用与兑换成本，完整gas或L1费拿不到标代理/未知，不借已撤回毛奖励计算。不推短样本日收入；可得日净利需可达路径与频次，否则未知。

总预算150物理RPC begin（含health/error/retry，跨所有进程自身/共享窗口保守计数留pool多attempt余量）、≤10官方GraphQL POST（只有确实缺字段才用）、30MB；每端点初始0.5RPS上限2，403/429退避，Alchemy最后兜底；3次连续全池/源失败、预算/06Z即保存停止。每响应raw/meta/ID先写盘，错误无ID标本地或未匹配，不归给相邻请求；SIGINT/finally留现场，不结束统一落盘。不联网重复旧全市场工作，不修工程。首检查点≤20分钟：override支持性+第一真实liquidate结果；无法低成本验证则交受限结论。

交付中文标签首段≤5行、短表：市场/仓数/清算者/合约返回seized-repaid/可达卖出/费后额或unknown/限制；数据hash、实际命令输出、provider计数/失败/停止与工作树SHA。英文commit只ownedfiles。一次产出后停，不二次验收循环，一级据结果继续/证伪/证据不足裁决。
