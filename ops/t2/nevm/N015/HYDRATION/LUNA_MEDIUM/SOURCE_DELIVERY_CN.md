# N015-HYDRATION v2 离线交付

- 工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-hydration-luna`；分支：`nevm/n015-hydration-luna`。
- 本轮仅读冻结缓存，网络请求数 0；没有另起后台任务或子代理。缓存目录保持只读。
- 工具：`tools/onchain_research/n015_hydration_triage.py`；测试：`tools/onchain_research/test_n015_hydration_triage.py`。
- 产物：本目录 `RESULT.json`、`PROPOSED_ROW.json`、`OFFLINE-RUN.log`；中文报告：`docs/onchain-research/nevm/N015_HYDRATION_CN.md`。
- 数据窗口/抽样率/全量 actor 失败费/总体循环上界/美元净额均 UNKNOWN；这里只审计 3 个锚点样本，不把样本当总体。
- 原始缓存 SHA256：decoded `bfe1fd436e6e5c5bf2b8f6043ead0a4c2055811c22a5319af83a85e45b58ae27`；non-empty `d9567751c68b2ed5fbee04c6a29e06c440c07dbff9d14698e1dadb7f8495e77f`；samples `36ee4f5b7ec64cf51a625bc7b78b03058725a893bd5b26ce564be6f7806adefa`。
- 运行命令：`python3 tools/onchain_research/n015_hydration_triage.py --cache '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HYDRATION/20261010T212613Z' --out ops/t2/nevm/N015/HYDRATION/RESULT.json`。
- 运行输出字段核验：strict `UNKNOWN`；window coverage `UNKNOWN`；样本 `3`；合成判据通过 `true`；实际费用与 tip 分列，包含关系 UNKNOWN。
- 测试命令：`python3 -m unittest tools.onchain_research.test_n015_hydration_triage -v`；实际输出 `Ran 6 tests ... OK`。
- 初次 runner 因 `extrinsicHex` 含 `0x` 前缀解析失败，修复前缀处理后重新运行成功；冻结数据未变。
- 判据要求真实 gross out/in、显式 dust、同 owner、完整 raw proof、至少两个实际 DEX pool 调用与费用包含关系证明；公式见 RESULT。
- 结论为负是可接受、甚至预期的结果。当前只能交 UNKNOWN 和排除证据，不得沿用旧报告 1508 全覆盖、3058 总数或量价代理结论。
- 公开链接及三个 hex SHA 在中文报告与 RESULT；Subscan 内容本轮未联网复核，URL 仅作为候选浏览器链接。
- 初始交付提交 SHA：`b32cd7af`（`Add offline Hydration tri-state evidence audit`）。该提交后 `git status --short` 无输出；本交付说明随后单独补录并另有提交。
