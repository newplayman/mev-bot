# NG_GAS 交付

- 观察窗：`[2026-09-11T09:42:25Z, 2026-10-11T09:42:25Z)`；NAVI 2242 events / 2236 tx，Suilend 366 / 320。
- gasPrice、epoch RGP 均来自 Sui GraphQL 历史交易效果，统一 MIST；覆盖 NAVI 2236/2236、Suilend 320/320。缺失 RGP 不填 1；RGP=0 标记 DEGENERATE。
- NAVI 倍数 min/p25/p50/p75/p90/p95/max：1/1.01/1.01/1.01/5/88.7575/525000；≥5x 255/2236（11.4043%）。前后 15 日 p50 差 0.00x。
- Suilend：1/5/73.52/450.1/832.345/3798.6045/17951.58；≥5x 241/320（75.3125%）。后半窗 p50 比前半窗高 46.51x。
- 高倍数尾部是观测分布；不据此认定 gasPrice 单独决定赢家。5x 为描述桶，不是已证实因果门槛。
- 同 checkpoint：预登记 76 distinct checkpoints，完整分页 76/76；4394 failed tx 中 54 笔执行了样本中观察到的同协议 liquidation package，4340 笔未识别为同协议调用。严格同一 owned position object 确认 0；27 个 checkpoint 存在 SAME_PROTOCOL_ONLY 候选，borrower/position 身份未确证，胜负倍数配对 UNKNOWN。
- 账本 461 个请求，461 HTTP 200，其中 1 个 GraphQL page-size 错误（100 > 50）后以 50/page 分页；最大响应 542574 bytes；所有 SHA/request/response/status/errors/bytes/time 在外置 ledger。3 份不同响应 SHA 的失败交易字段样例见 RESULT.json。
- 原始数据与逐页 PTB：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng_gas/20261011T112805Z/`（88720 KiB，约86.6 MiB，小于1GiB）。派生文件：`navi_tx_gas.csv`、`suilend_tx_gas.csv`、`checkpoint_comparison.csv`。
- 基线代码 commit `4c67bf9ff1ebbff5c7c030f9fa8482535eb36a11`；NAVI/NG1 source commit `327403e2d27a5b0983619a6c29a090a57a9adddc`；NF 采集 source commit `8cd42cc57c12fd3f423a554a70f18915993cac53`。
- 不确定项：无法从失败 PTB 确认 borrower/position 身份的候选只列 SAME_PROTOCOL_ONLY；未据此声称同仓竞争或“高 gas 仍败”。先前同一 SHARED 对象会误把系统/oracle/market 对象当仓位，已由严规则降级。
- 测试：`python3 -m unittest discover -s tools/onchain_research -p 'test_ng_gas_extract.py' -v`（7 tests，OK）；另 `python3 -m py_compile tools/onchain_research/ng_gas_checkpoint_fetch.py tools/onchain_research/ng_gas_competition.py tools/onchain_research/ng_gas_finalize.py` 成功。
