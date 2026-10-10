# G-025b：运行时 topic 与 Aave 冻结窗口实测

- **结论**：Aave v3 Arbitrum 原窗口完成正确 topic 扫描；其余协议及部署版本/准入资金仍 UNKNOWN/NOT_TESTED，不推断成零事件或可执行利润。
- 官方 IPool Solidity 源快照：`gen/g025b/raw/aave_ipool_master.sol`；SHA-256 `d708ba2c3cf29fe81083b7b8127ef61b7d750dc017399ebaa2951d6f61a93dda`。
- 运行时从官方声明生成 `LiquidationCall(address,address,address,uint256,uint256,address,bool)`；Ethereum Keccak-256 topic0 `0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286`。测试在真实扫描前断言该值。
- Arbitrum chainId 42161；地址 `0x794a61358D6845594F94dc1DB02A252b5b4814aD` 有代码。master 源与当前部署实现/版本的对应关系未经官方 registry/implementation 验证，版本 UNKNOWN。
- 冻结原区间 511410201..513624752 连续覆盖（2,214,552 blocks）；57 logs / 52 unique tx / 22 observable `tx.from` signers。Top signer 14/52=26.92%；Top event liquidator 14/57。签名者与事件 liquidator 分列。
- 52/52 交易取得 receipt；gasUsed 合计 77,031,617，`gasUsed × effectiveGasPrice` 合计 3,807,039,433,330,345 wei。响应未提供 Arb L1 fee；L1 成本/规则未核实，完整费用 UNKNOWN。
- 每条债务/抵押数量保留 raw uint256；各 reserve decimals 未核验，跨资产数量不可相加。价格、滑点、融资、库存退出和净利润均 UNKNOWN；G015 维持 LOW_COST_STANDBY。
- 331 HTTP 总尝试（329 扫描 + 2 个403诊断）；采集速率间隔至少 0.51s，单端点 429 即停，预算 3000。逐请求 body、状态及 SHA 位于外置 `gen/g025b/raw/requests.json`；原始 logs、逐笔 CSV/JSON、gas 与 summary 在外置 `gen/g025b/results/`。
- Silo v2 / Synthetix v3 / Euler v2：NOT_TESTED；本轮未建立官方部署 registry 与真实 pool/market/vault，故没有发出猜测地址/topic 查询。资金门槛 UNKNOWN。
- 验证：`python3 -m unittest tests.test_gen_g025b -v` → 4 tests OK；stdout 保存在外置 `gen/g025b/results/tests.stdout`。
- 旧错误 topic 空响应仍在原 G025 外置证据中，本次正确结果独立存储，不覆盖父 accepted 数据。

- **二级有界验收**：331 SHA、222连续区间、2笔raw抽测、4 tests通过；仅接受Aave事件画像。Maker/Sky入口与keeper/take利润本轮 NOT_TESTED，另三协议未测试，G025b整体部分交付，缺项列入续作，不标全任务完成。
