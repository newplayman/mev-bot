[DONE] G1 离线机会模板生成器与注册表初版已交付；B6d 阈值按裁决改为 <100k

## 交付

- `tools/base_liq/research/opportunity_generator.py` + `run_opportunity_generator.sh`：按 `(market_id, borrower)` 合并 observer 头寸、路由报价、抵押品注册表；执行 §7 借款币白名单、repay tier 上限、路由深度 ≥2× repay、报价新鲜度及已知硬过滤。输出 S0/S1 机会模板，不做网络访问、签名或广播。
- `tools/base_liq/research/collateral_registry.initial.json`：单独的待一级人工审核初版。根据本机挂载的 observer 快照收录 29 个 market_id、共 167 条头寸出现记录；未臆测市场参数或代币安全属性。全项 `pending`、`s0_shadow_allowed=true`、`s1_eligible=false`。人工补齐并批准每个市场前，模板只可 shadow；S1 sender 现要求 `s1_eligible=true`。
- README 已说明报价 JSONL schema、新机默认输入输出路径及 S0 动态信号/交易信封补齐接口。
- B6d fork 用例阈值由 `<60,000` 改为 `<100,000`，测试名同步更新；未改合约。

## 核验

- `python3 -m py_compile tools/base_liq/research/opportunity_generator.py tools/base_liq/sender/s1_gates.py`：退出码 0。
- `bash -n tools/base_liq/research/run_opportunity_generator.sh`：退出码 0。
- generator `--help` 正常输出参数；注册表计数检查显示 29 markets / 167 rows，全部待审、S0 shadow 开启、S1 关闭。
- `forge build --out /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-out --cache-path /Volumes/My Passport/Local-Migrations/codex-t2/tmp/c112/foundry-cache`：Solc 0.8.24 编译成功。未在本机连 fork；B6d fork 复跑与 gas 事件值交 c2。

## 闸门与待办

- 生成器纯读本地文件；本次无 RPC/WS/SSH，无 key2、密钥访问或签名广播。
- c2 请复跑 B6d（区块 50293052），确认 `NotLiquidatable` 与 `<100k` 断言，并回报实测 gas。一级请审核 `collateral_registry.initial.json`；人工核准后再将具体市场设为 S1 eligible。
