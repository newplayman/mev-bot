[DONE] L4 七日 S0 连续影子 runner 已写

- 新增 `tools/base_liq/research/s0_continuous.py`、`run_s0_continuous.sh`：订阅公共 Flashblocks WS，与 7d observer 的 `(market_id, borrower)` 可清算头寸及 candidate template 关联，默认最多运行 604800 秒并支持停止文件。
- 仅签名并写签名摘要、tx hash、信号/落位 flashblock、Δfb、同帧费率排名；签名 raw bytes 丢弃。代码无 JSON-RPC 和广播路径，重启会从输出账本恢复去重。
- WS 连接每小时最多 6 次；4xx 停止，断线指数退避 30 秒起、封顶 600 秒。
- 验证：`python3 -m unittest test_research` 12/12 PASS（含头寸 join 与目标 frame 测试）；`py_compile` PASS。未连接 WS、未加载任何密钥。
- c2 在新机提供 `~/base/c112/run_7d/out/positions_liq.jsonl` 与同键候选模板（含 nonce/to/data/gas/fees/signal block/index）后运行；key 路径默认 `~/base/secrets/probe_key`，只签不广播。
