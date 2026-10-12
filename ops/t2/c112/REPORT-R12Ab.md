[DONE] R12Ab 退回项已修复；sender/research 全量测试通过

## 修复
- `SenderAnvilTests.test_min_profit_uses_each_whitelisted_loan_token_units` 的 WETH 地址改为 canonical Base WETH `0x4200000000000000000000000000000000000006`。
- WETH minProfit 价格从 `eth_usd_guard_ok == True` 的 mock Chainlink 缓存读取并传入；未改 sender 地址/价格校验逻辑，也未放宽 fail-closed。

## 全量测试输出
执行目录 `tools/base_liq/sender`：
```
$ python3 -m unittest test_sender -v
Ran 37 tests in 0.404s
OK
mock opp_to_send_ms=0.206
```
执行目录 `tools/base_liq`：
```
$ python3 -m unittest research.test_research -v
Ran 17 tests in 0.039s
OK
```
- sender 全量包含本地 Anvil 测试；仅本地 127.0.0.1 Anvil RPC，无主网连接。
- 本修复仅调整单测夹具/缓存输入；未部署、未广播到外部链。
