# N015 WAX 只读结算证据交付

结论允许为负，甚至预期为负；本次结果为 `UNKNOWN_INCOMPLETE_OWNER_ASSET_GRAPH`，不粉饰成套利发现，也不代表全网为零。

## 样本与边界

- WAX 主网 chain_id：`1064487b3cd1a897ce03ae5b6a865651747e2e152090f99c1d19d44e01aea5a4`。官方 WAX 文档链接到 EOS Nation endpoint 验证页；该报告 URL 本次 HTTP 404（响应 SHA 在 RESULT）。4 个公开 chain RPC 均返回此 chain_id；测试网与主网分开。
- 只读 Hyperion：`https://api.waxsweden.org/v2/history/get_actions?account=alcordexmain&limit=100&sort=desc&after=2026-10-11T00:47:39&before=2026-10-11T01:47:39`。UTC 窗口 3600 秒；一页、58 条，实际时间戳 `00:54:24.500–01:38:17.000`，块 `460385951–460391216`。对应 HTTP 200、延迟、完整字节数与 SHA 见外置缓存 metadata。账户动作不是全网分母；完整性/覆盖率 UNKNOWN。
- head/LIB 快照：01:41:58.963Z 为 `460391656/460391541`；01:47:34.912Z 为 `460392330/460392213`。快照跨度约 336 秒，不能代表整个历史查询窗口的 head/LIB 轨迹。
- 四个 raw `get_transaction` 响应均 `executed=true`，共 4 个真实 WAX 交易；每个交易保留完整 history action/receipt/auth 数据及 raw SHA。Hyperion `get_actions` 可重复列出通知接收方；分析用 `(trx_id, action_ordinal)` 去重，并保留 `act.account` 的 canonical action。12 条去重后的 Alcor `buymatch/sellmatch` 中，1 条同买卖方自成交候选排除。4 笔样本不足以证明同 owner、同 token contract/symbol/precision 的 gross A 出入与中间币归零闭环，合格闭环数为 UNKNOWN。
- DEX action 的实际合约账户为 `alcordexmain`，样本是订单簿 match，不据此宣称 AMM 池机会。NFT 资产 ID 库存移动不算 fungible 闭环；LP、赠款、staking、claim 排除。

## 成本与判据

- 闭环式：同 owner、精确资产键 `owner + contract + symbol + precision`，至少 2 笔已执行 DEX 成交，gross A 回收 − gross A 支出；各中间 fungible 库存归零并披露 raw dust。净利润 = gross A 回收 − gross A 支出 − 成功手续费 − 同 actor 失败费 − 小费。任一项缺证则 UNKNOWN，不用转账数或净余额替代 gross。
- Hyperion health 报告 `resource_usage=false`，CPU/NET/RAM、payer/delegate、失败手续费/小费、USD 定价来源均 UNKNOWN。免费读取接口不等于执行成本 0；不假定稳定币等于 1 USD。
- 日化公式仅在覆盖证实后使用：`net_profit × (86400 / observed_window_seconds)`；可达覆盖比 = `观察到的 eligible blocks / 全部 eligible blocks`。分母缺失时为 UNKNOWN。无候选、签名者、top1、3–4 跳路径、净利润或可达覆盖数据；研究建议档位为待命取证，不是交易信号，不因 100 USD 关闭。

## ICON 缓存隔离核对

ICON 目录实际为 202 文件（77 block、4 tx、4 receipt 及 metadata 等），不是 WAX 证据。抽核 4 笔真实交易皆 `nid=0x1` 且回执 `status=0x1`；raw 交易时间约 2026-10-10 18:04 至 2026-10-11 00:18 UTC。metadata 有请求 UTC、状态、SHA，但无 endpoint URL 与分页/全量清单；因此不能声称全量覆盖。ICON 数字未用于 WAX 判据。

## 可复核材料

- `RESULT.json`、`PROPOSED_ROW.json`：机器可读范围、判据、UNKNOWN、source URLs、端点观测、raw SHA、成本与覆盖公式。
- 外置 raw：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/WAX/20261011T002115Z/`（约 300 KB；无密钥/凭证）。
- 命令输出：`PYTHONPATH=tools/onchain_research python3 tools/onchain_research/n015_wax_test.py` → `Ran 2 tests ... OK`。两项均为 synthetic-only 单元测试，不是交易证据。`python3 tools/onchain_research/n015_wax_analyze.py` → 58 rows、12 match actions、4 executed raw tx、1 self-cross excluded、decision `UNKNOWN_INCOMPLETE_OWNER_ASSET_GRAPH`。
- 源码：`tools/onchain_research/n015_wax_probe.py`、`n015_wax_analyze.py`、`n015_wax_test.py`。浏览器交易链接：`https://api.waxsweden.org/v2/history/get_transaction?id=<trx_id>`（tx IDs 与各自 SHA 在 RESULT/raw）。
