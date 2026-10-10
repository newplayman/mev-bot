# N015 Aptos 复核交付

## 状态

严格循环数 UNKNOWN（不等于0）。用户指定本轮不联网、不派子代理、不起后台；执行只读取既有缓存。结论为负可接受，不粉饰。未做费用报价现时核验，设施支出/覆盖比/我方可达净额 UNKNOWN。

## 文件与数据

- 代码：[n015_aptos_strict_gate.py](../../../../../tools/onchain_research/n015_aptos_strict_gate.py)
- 报告：[N015_APTOS_CN.md](../../../../../docs/onchain-research/nevm/N015_APTOS_CN.md)（17行）
- 数字：[RESULT.json](RESULT.json)；拟议行：[PROPOSED_ROW.json](PROPOSED_ROW.json)
- 原始缓存目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/APTOS/20261010T204320Z-high-luna/`；从 high 目录只读复制并保留 backup_medium。
- 窗口原始交易文件 SHA256：`b84308d16b971b56be99282fadbc2d0eeea3f70170f91467adff94e5cd46c629`；100笔缓存中版本窗命中57笔。
- 3笔实样：`7560910505`（成功，gas 1484×105=155820）、`7561230772`（成功，2250×105=236250）、`7561300249`（失败，2145×120=257400）；浏览器链接及hash见RESULT。各样均缺严格证明所需字段，故认证拒绝。
- 窗口缓存会计：成功51笔合计3,848,880 Octas；失败6笔合计1,619,280 Octas。缓存完整性未知，不外推为完整actor账本。手续费逐笔 `gas_used × gas_unit_price`。
- 原窗口/抽样元数据：UTC `2026-10-10T19:45:11.853308Z–20:45:11.841526Z`，版本`7560854944–7561326546`，区块`1103555761–1103655544`；随机300/471,602=0.0006361296，n=0导致DEGENERATE，估计UNKNOWN。
- 数据方法/浏览器/价格源URL：`https://fullnode.mainnet.aptoslabs.com/v1`、`https://explorer.aptoslabs.com/`、`https://api.binance.com/api/v3/ticker/price?symbol=APTUSDT`。价格快照窗口外，USD实现净额UNKNOWN。

## 验证

实际命令与输出：

```text
$ python3 tools/onchain_research/n015_aptos_strict_gate.py
offline gate: positive synthetic=PASS; negative synthetic=5/5 rejected; real cached samples=3/3 rejected as UNKNOWN
window cached actor rows=57; failed=6; strict_count=UNKNOWN
raw_cache_sha256=b84308d16b971b56be99282fadbc2d0eeea3f70170f91467adff94e5cd46c629; samples=3; no network requests
$ python3 -m py_compile tools/onchain_research/n015_aptos_strict_gate.py
(exit 0; no output)
```

合成正例使用明确的同owner A流入/流出、dust界内和两次实际DEX调用；5个合成反例分别验证错误sender、错误资产owner、dust超限、A净负、DEX调用不足均拒绝。实样检查是原始缓存，不是模拟回执。

## Git

分支为当前工作树既有 `nevm/n015-aptos-luna`。本次只提交N015任务文件与REPORT。实现提交：`1d341e12786b76e47082c4b2b35a99310b2074ea`。提交后命令 `git status --short --branch` 输出：`## nevm/n015-aptos-luna`（无变更）。后续仅将本段提交哈希补入交付说明。
