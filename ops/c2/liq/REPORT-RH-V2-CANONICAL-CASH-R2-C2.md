[DONE] 2026-10-13T20:07Z：现金桥2a6a051d/87a812f7二轮部分接受；当前不能证明真实日PnL。

- AMD原r2-cash-receipt-tests SHA06d0f22e，2+9PASS；全lib补真实golden后103PASS7FAIL1ignored，SHA07d787b9；lib/bin编译日志3817271c通过；全tests/bins编译70519b0b因RunArgs Clone失败。
- 11 order_adapter确因漏真实golden、已恢复；7 live_e2e为启动quote-mode/block-final/readiness，不能全归因拷贝缺失，不称全量绿。receiver不可为过测试加可双消费Clone，已交主source executor下一独立集成单解决。
- CashSnapshot/produce_daily_cash_bridge/durable日JSONL只注入API；balance/价格/独立header实际来源未接，旧price借用/缺腿不记0。原byte/source同期manifest仍缺，不回填。
- 两轮部分收口不第三轮修parser；立即同受控luna接新ACTUAL-CASH-INPUTS实现真实受控只读adapter+runner/daily调用，当前只mock、不访问真实RPC/key/feed、不签发；20:23守护20745，原3825/87884截止作废。
