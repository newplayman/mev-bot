# N015-STACKS luna-medium 有限交付

- 执行器 codex gpt-6-luna-medium；分支 `nevm/n015-stacks-luna`；冻结输入只读，本轮网络请求 0 次。
- 冻结数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z`；本轮输出：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/STACKS/20261010T221023Z-luna-medium/verification_manifest.json`。
- 原始缓存占用约 7,677,232 bytes；未复制原始数据。工具：`tools/onchain_research/n015_stacks_verifier.py`。
- gate 只累计明确 transfer，排除 mint/burn；需事件中至少两个池各出现两种资产；event_count 与返回 events 不等时拒绝候选；身份关系不明不升为严格套利。
- 命令：`python3 tools/onchain_research/n015_stacks_verifier.py`；退出码 0；输出：`Verified 17 raw tx pages and 209 candidate details. Total txs: 771`。
- 同一命令自测：`All 6 self-tests passed successfully.` 覆盖双池、赠款、单池、失败、mint、详情截断。
- 同一命令 gate：`0 confirmed cycles; 11 owner-unknown cycle-shaped candidates; 28 excluded/unknown.` 不是全链零或上界。
- 详情 manifest 209 条、唯一 payload 208；19 笔详情超过 50 events 截断，完整 189 笔；非概率样本。
- 三笔 raw 复核：success、12/12 events、sponsored=true；sender、金额及 pool transfers 见原始缓存；sender、rock/vault、bubo、beneficiary 共同 owner 未证。URL/SHA/断言在 RESULT.json。
- 旧会话 8 笔与旧 verifier 13 笔均拒收；本轮不报告收益、毛额或费用归属。
- 误操作披露：首次执行沿旧路径把 verification_manifest 写入既有 `20261010T221023Z-quota-resume-medium`；未删除/改动冻结输入。之后切换至本轮 luna-medium 路径并成功复跑。旧目录误写需一级知悉。
- 费用、失败 actor、tips、USD/UTC 定价、设施报价、可达净额、owner gross flow 均 UNKNOWN；日化不计算；经济总判据 DEGENERATE，建议 PENDING_LEVEL1_RULING。
- 报告：`docs/onchain-research/nevm/N015_STACKS_CN.md`；结果与拟N003行：本目录 RESULT.json、PROPOSED_ROW.json。来源 URL 同 RESULT.json，未联网补查。
- 代码与结果提交 SHA：`f5af480da0f3ab5222ad8aeb9df795083261fa99`；其后仅补记交付元数据，最终提交后状态由最后一行核验。
- 最终交付核验：`git status --short --branch` 输出 `## nevm/n015-stacks-luna`（无修改项）；最终 HEAD 含上述交付与报告元数据。
