[NEED-APPROVAL] G-008 只读报价/成交闭环候选实现已提交待上级 review；12 小时观测未启动。

## 1. 任务范围与 Phase 2 机制交付
- **工作区与分支**：隔离工作树 `wt-gen-g008`，独立分支 `gen/g008-uniswapx`。
- **定位边界**：只读公开 Orders API、allowlist QuoterV2、共享 RPC receipt；不含钱包、签名、交易、生产部署。响应原文、时间、状态码、SHA256 与事件关联写入外置 `onchain-research-data/gen/g008/`。
- **官方规则**：API 上限 4 req/s；429 冷却期间停止请求。官方链接见研究规范：[Filler FAQ](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq)、[overview](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/overview)、[API schema](https://github.com/Uniswap/uniswapx-service/blob/main/swagger.json)。
- **真实 API 样本**：早先 open-filter 空、无状态返回 3 个 filled；后续 1 次 `open&limit=1` 返回真实开放单。3 个填单均早于 decayStartBlock，归为 exclusive，排除 open 竞争分母。
- **报价与成交集成**：Dutch_V3 曲线整数解析 + cosigner overrides；限定 T007b + 白名单 + allowlisted V3 factory 路线。真实 open 样本 5 候选/1成功，pinned block 84203975，输入最小 raw `532087713563998864668833`。Native ETH 以 WETH 1:1 单位询价但未模拟 unwrap。真实 filled 样本通过唯一 BaseReactor Fill receipt 证明，block 84182068，filler 匹配 exclusive filler，timestamp 仅标 API_REPORTED。
- **未知与边界**：best 仅限成功候选，失败路线可能更优；跨腿共享池、gas转换、token tax、transfer/callback成本未联合模拟时 gross/net/profit 均 UNKNOWN。7-route 历史样本 4 成功/3失败，仅最小成功报价。Quote 是当前状态，不是成交前历史报价。
- **覆盖核算**：有效 wall-clock 仅计不超过 10 秒的成功观测间隔；429、HTTP错误和超 gap 记不可用；deadline 无效/过期/naive 在联网前 fail-closed。单次成功只有 0 秒有效覆盖。

## 2. 离线定向测试验证
- **测试结果**：43 项定向离线测试通过：`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider tests/test_gen_g008_uniswapx_collect.py tests/test_gen_g008_route_quote_fill.py -q` → `43 passed in 2.44s`。此外有真实 paced API/RPC open quote 与 Fill receipt hook 抽验，证据在外置目录。

## 3. 已知未完成事项 (Known Incompleteness)
1. **12 小时有效覆盖未采集**：待上级审阅代码与边界后启动；deadline 设为实际 UTC 启动时刻 +12h。中断/超 gap 后有效时间不足 12h 时明确补采，不宣称完成。
2. **报价限制**：V3 watchlist 仅 bounded candidate set；历史 3 个填单均 exclusive。当前净利、gas token、税及真实可交易收益未知。
