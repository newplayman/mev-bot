[READY] G008只读采集器与离线测试就绪；>=12h长跑采集尚未获上级代码审查批准。

## 1. 任务交付概况
- **工作区与分支**：隔离工作树 `wt-gen-g008`，独立分支 `gen/g008-uniswapx`，未改动主仓库。
- **采集脚本**：`tools/onchain_research/gen_g008_uniswapx_collect.py` 支持 `--dry-run` 及有界操作。
- **离线测试**：`tests/test_gen_g008_uniswapx_collect.py`（17项测试全部 PASS，0.36s）。
- **研究规范**：`docs/onchain-research/gen/G008_RH_UNISWAPX_CN.md`。

## 2. 关键设计与测试证据
- **速率控制与退避**：单调时钟令牌桶严格限制 `<= 4.0 rps`；遭遇 HTTP 429 立即根据官方 Filler FAQ 停止轮询冷却，不强行重试避免延长 5 分钟滑动窗口。
- **多输出腿支持**：逐腿保留 `token`、`amount`、`recipient`，严禁跨币种混同求和。
- **窗口期切分**：精确依区块与 `decayStartBlock` 区分独占与开放期，无独占者订单直接入开放期。
- **防伪填单核验**：API `filled` 仅作为观测值；必须匹配链上 Reactor `Fill` 事件、干净填充、正确 Nonce 方才确认成交，杜绝虚假归因。
- **保守成本估值**：报价、价格、gas 或回调成本缺失时严格保留 `UNKNOWN`，严禁毛利推断净利。

## 3. 约束与待决事项
- **外部数据隔离**：所有事件与检查点落盘于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g008/`，仓库内不留任何缓存数据。
- **无破坏性与只读保证**：无钱包/私钥操作、无签名交易、不改动共享池与 pacing.db、不触碰 Alchemy。
- **长跑审批**：12 小时长跑采集尚未启动，无后台常驻进程，静待上级审查代码后决定。
