# G-AQ ETH PT 历史现金退出路径

- 24 个冻结 GA2 正债务、HF < 1 状态，SHA 与 parent-review1 99 状态绑定、GA0 源输入均通过；1140 条既有 RPC 的 ID/method/params/body SHA 与修复 oracle/IRM ID、block、返回值均核验。
- 首次提案被纠正：现以 Morpho 官方 Taylor 连续复利、`SharesMathLib` 虚拟份额和 canonical round-up/down 重算。24/24 全份额 `toAssetsUp` 精确等于 GA2 接受债务；25/50/100% 三种份额场景逐项重算。
- 例：首状态利息 2,043,226 loan raw units；全额 debt 为 791,807,422,527，拟议还款与接受债务一致。Collateral short 场景标 infeasible，不截断为抵押余额；给出最大可行份额 ceiling。
- PT decimals 未核实，均为 UNKNOWN；不将 event decimals 当作抵押 token decimals。所有 collateral 数量均为 raw units/ceiling。
- 复用 4 个旧精确 block metadata probes：market code、readTokens PT/SY/YT、expiry、SY assetInfo/getTokensOut；USDC/USDT 各 2 个 block。原始响应 ID、方法、参数、ABI 解码均在离线审计中逐项绑定。
- 路由覆盖 8 个有同块 market 身份证据的候选状态，16 个 UNKNOWN；现金 quote 0。SY redeem token 不是 USDC/USDT；不能由资产标识推导为可达现金路由。quote 和 route completion 均未证明。
- 净 USD、FX、receipt gas/L1/协议费、flash/capital 成本、实际捕获及 winner 因果均 UNKNOWN；不作 G015 通过或放弃结论。
- 最终修复产物位于外置盘 `gen/gaq_pt_route/out/repair-out/`；manifest 分别绑定首提案、旧 ledger、新 proposer SHA。旧采集 28 HTTP/8,520 CU，修复 0 HTTP/0 CU；当前全局账本 109,989 CU。预算闸门按所有 `gaq-pt-route-*` journal 预留计数，包含孤儿预留。
- Morpho 公式来源路径及内容 SHA 写入矩阵；Pendle primary snapshots URL/SHA 位于 `gen/gaq_pt_route/source_snapshots/manifest.json`，目录只用于候选发现。
- 离线复核：`python3 tools/onchain_research/gen_gaq_pt_route.py --offline-audit`；回归：`python3 -m unittest tests/test_gen_gaq_pt_route.py -v`。

二级最终验收 T189：11tests/离线audit通过；父24状态×3场景独立整数复算、28原响应SHA/ID/参数与预扣账核过。仅接受历史元数据及计息条件提案；公式可行不代表交易可执行或赢家因果，PT decimals/退出报价/净USD仍UNKNOWN。新采集通用路径未做完整在线验收。全局109989CU；修订未新增请求；无第三审。
