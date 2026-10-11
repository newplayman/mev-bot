# N-G2 NAVI 交付记录

## 裁决

`RESULT.json` 为 `DATA_BLOCKED`，不是零收益/负收益结论。已复用 N-F 冻结窗完整 NAVI event raw：2,242 events / 2,236 unique tx / 53 event senders。逐笔与逐日 CSV 有 2,242 行和 30 日，reward、USD、净收益、bucket、trimmed daily net 在缺证范围保留 UNKNOWN。

当前上游 Move 源说明 `LiquidationEvent` 无 reward 字段；`collateral_amount` 含 liquidator collateral 与 treasury，实际 executor collateral 不含 treasury。实际 bonus 又依赖各资产 liquidation_bonus、treasury_factor、e-mode、oracle decimal。当前主分支实现与冻结窗部署世代不等价的证明未取得；当前 coinMetadata 两币 decimals 同时覆盖 518/2,242 events；事件没有 `Price.decimal`。故无充分依据计算全窗 USD 奖励或运行 50 USD/day 推进判据。

3 个真实交易 PTB / effects 抽样已记录：同资产 0 raw collateral 中位样本 gas=0.005502964 SUI；最大 raw collateral 样本 gas=579.260897068 SUI；7-event 单笔 gas=0.012356428 SUI；三者 gasSponsor=sender。前者的比较排序仅是 collateral_amount raw，不代表 reward 排名。2/3 抽样 tx 有准确 `oracle_pro::update_single_price_v3` package/function；3/3 有明确 flash borrow/repay PTB（Cetus、pool flash_swap、NAVI pool quote）。样本不足以推总体比例，flash 数量/费用/现金需求及历史触发延迟仍 UNKNOWN。

## 请求与 SHA 样例

新请求均在外置目录 `raw_manifest.jsonl`，每项含 request、request SHA、response SHA、状态、字节数和时间。共 16 HTTP requests：Sui GraphQL 10、GitHub 官方 API 6；最大响应 90,076 B，原始目录总计 450,294 B（≤1 GiB）；执行时外置卷可用 659,433,260 KiB（≥2 GiB）。无付费/key/注册/安装/SSH、未调用价格 API；无后台采集。

- seq 4 Sui 三 tx query request SHA `85774b19a0df5f6c9a3e70c21d76ff56a23f8ebbc3adbbc43a9c3772034f444f`；response SHA `fcced4c444ed5ff645f4edd174c408eea8f4b811be01bf8797bfde22651c14a6`；47,670 B；字段 digest/sender/transactionJson PTB/effects timestamp/status/balanceChangesJson/gasEffects summary。
- seq 7 Sui gas sponsor query response SHA `a3fc4e6e57b4e41b41ff9de11e60e9d87c0080694ad75e09b9350f2625c4344a`；2,810 B；字段 gasSponsor、computationCost、storageCost、storageRebate、nonRefundableStorageFee、balance changes。
- seq 9 官方 GitHub `lending.move` raw response SHA `b45fc95cabb426638981f4326aadcb9adc8ac468fb1d1a2baab123e08fbfde9e`；45,323 B；NAVI liquidation event emit 与返回资产字段。
- seq 13 官方 GitHub `logic.move` response SHA `4fa80aa965f87550e357d386016c64a5dd903fe71f9ead9256b753edc27216db`；50,191 B；liquidation_bonus / treasury_factor 公式。
- seq 16 官方 GitHub `oracle.move` response SHA `7a9789e584c58496350970353173ff8d934989681ae9bf1af878350b6b784cc6`；11,509 B；Price 的独立 `decimal` 字段及 `get_token_price` 返回值。

失败/限额响应也已记账：seq 3/5 GraphQL 字段校验错误；seq 10 GraphQL 一次请求 alias 数超 21；seq 15 GitHub API 错误路径 404。它们均不是零值。更正后的 schema / 分批查询留在后续 seq；无 429。

N-F 原始 manifest SHA256 `b50acd7857af436596dbd5f6ec9a9f0a2aad51d92d48815784d6aa2b151cf7fc`，N-F `RESULT.json` 分析源提交 `8cd42cc57c12fd3f423a554a70f18915993cac53`。N-G2 raw manifest SHA256 见 `RESULT.json`。本工作树源提交为 `327403e2d27a5b0983619a6c29a090a57a9adddc`。没有改动 NF/NF raw、NC、ND、NE 或其他题目文件。

## 复跑

离线分析：`python3 tools/onchain_research/ng2_navi_analyze.py`

语法检查：`python3 -m py_compile tools/onchain_research/ng2_navi_analyze.py tools/onchain_research/test_ng2_navi_analyze.py`

实际测试：`python3 -m unittest tools.onchain_research.test_ng2_navi_analyze -v`；5 tests passed，覆盖 event/tx/actor counts、30 日覆盖、判据输入翻转、每条 raw SHA、PTB oracle/flash calls。

可翻转阈值：输入 `trimmed_daily_net_usd` 与 share（0.05–0.10）；`trimmed net × share >= 50` 返回 `FORWARD_CANDIDATE`，低于返回 `NOT_CANDIDATE`，缺值返回 `DATA_BLOCKED`。5%需要在位者 trim 日净 $1,000，10%需要 $500；实际值 UNKNOWN。
