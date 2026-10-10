# N015-COSMOS 交付说明 (DELIVERY_CN.md)

## 1. 任务基本信息
- 分支：`nevm/n015-cosmos`
- 最新提交 SHA：`1ef9a770` (及当前收尾更新)
- 工作目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-cosmos`
- 模式：只读普查（无交易、无私钥、无RPC写入、无脱管后台任务、无子代理）
- 数据存储：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/COSMOS/20261010T204320Z-high` (总大小约 12MB，原始字节全量落盘)

## 2. 交付产物与验证命令
- 普查主执行脚本：`tools/onchain_research/n015_cosmos_census.py`
- 关键样本独立离线复核断言脚本：`tools/onchain_research/n015_verify_samples.py`
  - 运行命令：`python3 tools/onchain_research/n015_verify_samples.py`
  - 实际执行输出：
    ```
    === N015 INDEPENDENT SAMPLES & DETECTOR VERIFICATION START ===
    [OFFLINE] Loaded proofs/osmosis_txs_h72288001.json (len=287640, sha256=e7b701d248308281...)
    Sample 1 PASS: Osmosis 3-hop cycle verified, net asset A profit = +12867 ibc/498A0751..., intermediates = 0
    [OFFLINE] Loaded proofs/osmosis_txs_h72288005.json (len=50099, sha256=4b30aac22da0be90...)
    Sample 2 PASS: Osmosis Wasm 3-hop cycle verified, caller principal 5617029 repaid, contract net profit computed = +7925 USDC, router intermediates = 0
    [OFFLINE] Loaded proofs/injective_txs_h186731901.json (len=547882, sha256=553fb7164fb12978...)
    Sample 3 PASS: Injective 3-hop cycle verified, initial=18360090 USDT, returned=18370958 USDT, net profit=+10868 USDT, USDC dust=1
    [OFFLINE] Loaded proofs/osmosis_txs_h72288024.json (len=335568, sha256=4713b35526922747...)
    Sample 4 PASS: Failed competitive arbitrage verified (code 7 slippage error, fee burned = 122200 uosmo)
    [OFFLINE] Loaded proofs/injective_txs_h186731300.json (len=93722, sha256=8d9acecc7a674e6d...)
    Sample 5 PASS: Injective positive detector exclusion verified (reason = ORDER_CANCEL_UPDATE_ONLY_NO_CYCLE)
    === ALL 5 SAMPLES AND DETECTOR ASSERTIONS VERIFIED (EXIT CODE 0) ===
    ```
- 结构化数字报告：`ops/t2/nevm/N015/COSMOS/RESULT.json`
- 拟新增总表行：`ops/t2/nevm/N015/COSMOS/PROPOSED_ROW.json`
- 核心中文报告：`docs/onchain-research/nevm/N015_COSMOS_CN.md` (25行，严格符合<=40行限制)

## 3. 覆盖与限制总结
- **Osmosis**：真实冻结窗口高度 `72287600`（2026-10-10T20:29:08Z）至 `72290300`（2026-10-10T21:29:22Z），共 2,701 块（3,614.55s）。纯随机抽样 40 块（抽样率 1.4809%，日化因子 1614.08）。协议内 ProtoRev 回溯模块检出 6 笔套利并内化入金库；外部交易失败率高达 61.45%（51/83），外部套利受 Skip Auction 拍卖竞价压制；我方可达净额维持 UNKNOWN。
- **Injective**：真实冻结窗口高度 `186731300`（2026-10-10T20:29:03Z）至 `186737330`（2026-10-10T21:29:08Z），共 6,031 块（3,605.29s）。纯随机抽样 40 块（抽样率 0.6632%，日化因子 3613.29）。正向检测器在 348 笔抽样交易中检出 5 笔严格多跳闭环套利（MsgPrivilegedExecuteContract 跨 AMM+订单簿+CLMM 组合），日化推演约 18066.4 笔/日；非套利交易排除分布：操作不足 2 次 288 笔、挂单取消/维护 54 笔、无闭环 1 笔；失败率 5.17%；我方可达净额维持 UNKNOWN。
- **裁决建议**：两链均建议为「低成本待命（一级裁决建议）」，维持零成本免鉴权观察，不作执行投入。
