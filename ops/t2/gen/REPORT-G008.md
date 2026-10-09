[BLOCKED] G-008 五项报价/异步/Fill 修正待上级复核；12 小时观测未启动。

## 1. 任务范围与 Phase 2 机制交付
- **工作区与分支**：隔离工作树 `wt-gen-g008`，独立分支 `gen/g008-uniswapx`。
- **定位边界**：只读公开 Orders API、allowlist QuoterV2、共享 RPC receipt；不含钱包、签名、交易、生产部署。响应原文、时间、状态码、SHA256 与事件关联写入外置 `onchain-research-data/gen/g008/`。
- **官方规则**：API 上限 4 req/s；429 冷却期间停止请求。官方链接见研究规范：[Filler FAQ](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq)、[overview](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/overview)、[API schema](https://github.com/Uniswap/uniswapx-service/blob/main/swagger.json)。
- **真实 API 样本**：早先 open-filter 空、无状态返回 3 个 filled；后续 1 次 `open&limit=1` 返回真实开放单。3 个填单均早于 decayStartBlock，归为 exclusive，排除 open 竞争分母。
- **报价与成交集成**：open 还须满足 zero `exclusiveFiller` 或 pinned head `>= decayStartBlock`。route search 限 T007b + 白名单 + allowlisted V3 factory；同 input token输出直接扣 raw。`gross_input_raw` 是 `ROUTE_MODEL_ONLY`（可能为负）；native/WETH归一化的wrap成本 UNKNOWN。真实 open 样本5候选/1成功；真实 fill receipt block 84182068，filler匹配exclusive filler。独立 block-header只读证据与API timestamp一致 `2026-10-09T13:11:49Z`。
- **生产/worker隔离**：Hook仅做有界语义队列写入；worker异步执行报价/Fill，不阻塞API producer。相同订单版本去重，terminal不反复poll；queue full/not drained为UNKNOWN。报价保留观察时间、worker延迟和pinned block。
- **未知与边界**：best仅限成功候选，失败路线可能更优；跨腿共享池、gas转换、tax、transfer/callback成本不代表净利。net/realized PnL保持UNKNOWN。7-route历史样本4成功/3失败；Quote非成交前历史报价。
- **覆盖核算**：有效 wall-clock 仅计不超过 10 秒的成功观测间隔；429、HTTP错误和超 gap 记不可用；deadline 无效/过期/naive 在联网前 fail-closed。单次成功只有 0 秒有效覆盖。

## 2. 离线定向测试验证
- **测试结果**：三套定向测试 `77 passed in 31.95s`：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider tests/test_gen_g008_route_quote_fill.py tests/test_gen_g008_uniswapx_collect.py tests/test_gen_rh_rpc_pool.py -q`。独立真实header probe与API秒值相同；完整证据在外置目录。

## 3. 已知未完成事项 (Known Incompleteness)
1. **12 小时有效覆盖未采集**：待上级审阅代码与worker关闭边界后启动；deadline 为实际 UTC 启动时刻 +12h。中断/超 gap 后有效时间不足12h时明确补采，不宣称完成。
2. **报价限制**：V3 watchlist 仅 bounded candidate set；历史 3 个填单均 exclusive。当前净利、gas token、税及真实可交易收益未知。
