# N015-ICON 部分交付

## 判定

`UNKNOWN_RAW_ONLY` / 研究建议「待命」。结论为负是可接受、甚至预期的结果，不粉饰：4 笔已核验真实交易样本中，严格同 owner、同资产 gross 付出又回收且净正、包含至少两次真实 DEX 成交的样本数为 0。它不代表全网 0。

## 范围与证据

- 主网识别：4 个缓存交易体均为 `nid=0x1`。官方 DevPortal 列出的主网 RPC 为 `https://ctz.solidwallet.io/api/v3`，nid=1。当前官方 RPC 实测 18/18 HTTP 403；其中 8 次因首次脚本误把 meta 文件当交易造成无效哈希请求。修复脚本已排除 meta 并在首个 403 停止；未绕过、未重试。
- 缓存原始 170 文件，684 KB；原缓存交易/回执及区块响应 SHA-256 核验无差异。缓存中 75 个唯一区块高度，119368913–119370680；75/1768=4.2421% 只是本地高度范围的取样比例，选择方式未知，不是全网覆盖率。块请求窗口 2026-10-11 00:25:15–00:26:12 UTC。
- 4 笔真实交易及回执、浏览器链接、sourceUTC、bytes、SHA、交易发起者和 SCORE/资产身份见 [RESULT.json](RESULT.json)。识别依据是 SCORE 地址；未用 symbol 推断资产。
- 排除断言：00ee… 是带 `Message` 的跨链路由，异步 xCall 不构成同笔循环；6d93… 为 withdraw/Supply/UserKicked；d24d… 为 unstake/UnstakeRequest；aecee… 是 oracle relay。Transfer 或方法名都未作为 DEX 成交证明。owner gross ledger、中间资产 near-zero、raw dust 均 UNKNOWN。
- 4 笔成功回执 stepUsed×stepPrice 合计 0.8893821 ICX；分别 0.01157845、0.115202825、0.0051988625、0.7574019625 ICX。回执未给 feePayer；失败样本数为 0，因此失败费 UNKNOWN。小费、资产利润、USD 定价、日化、候选签名者、Top1/3–4跳、可达覆盖比均 UNKNOWN。
- ICON DevPortal: https://icondev.io/introduction/the-icon-network/mainnet；RPC schema: https://github.com/icon-project/icon-rpc-server/blob/master/docs/icon-json-rpc-v3.md；浏览器: https://tracker.icon.community/transaction/<txHash>。

## 可复跑命令与输出

- `python3 -m py_compile tools/onchain_research/n015_icon_probe.py tools/onchain_research/n015_icon_cache_audit.py` → exit 0。
- `python3 tools/onchain_research/n015_icon_cache_audit.py` → `transactionSampleCount=4`, `sampled heights=75`, `observedLoopCount=0`, `classification=UNKNOWN_RAW_ONLY`, `cacheIntegrityMismatches=[]`。
- 结构化结果：[PROPOSED_ROW.json](PROPOSED_ROW.json)。缓存及完整 RPC 原始响应位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/ICON/20261010T235239Z`。

## 提交

- Deliverable commitSHA: `0c5705ff62a473712ffaa8129860f0ed40ea6134`；提交后工作树干净。
