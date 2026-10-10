# N015-COSMOS Luna 离线复核交付

- CWD：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-cosmos-luna`；branch：`nevm/n015-cosmos-luna`。
- 本轮只读缓存，网络请求 0；原始缓存只读，重算文件：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/COSMOS/20261010T204320Z-high-luna/offline-recount.json`（357,635 bytes，SHA256 `8fcc58936f7e20b13d12ef19e28bc04fc2146a827c41a6e4c8ce7661430c5056`）。
- 规则修复：要求同一 owner A gross out/in 和正净额；排除 gift-only、未成交/重复事件、多正库存、native fee 外的真实库存损失；Authz 使用唯一 inner sender；只对实际 swap/fill 事件计数；费用单独核算。
- 全链原始样本重算命令：`python3` 离线内嵌脚本读取 frozen `raw/{osmosis,injective}`；输出 `COUNTS {'osmosis': (83, 0), 'injective': (348, 2)}`。
- 独立验证命令：`python3 tools/onchain_research/n015_verify_samples.py`；输出 `SYNTHETIC PASS`、Osmosis样本1/2、Injective样本3、Osmosis失败样本4、Injective排除样本5均 PASS，exit 0。
- Injective 2/348 的原因：取消/挂单 54、归属或会计 UNKNOWN 57、非闭环 235；原 5 笔和 18,066.4 笔/日推断撤回。Osmosis随机样本 0/83 不代表总体零。
- 样本原始响应 SHA、浏览器链接、金额、owner、fee/dust 字段在 `RESULT.json`；研究结论在 `docs/onchain-research/nevm/N015_COSMOS_CN.md`（<=40行）。
- 真实候选仅 2 笔，第三候选不足；不伪造候选、日化、美元净额或上界。成功/失败总 fee、tips、资源抵扣、设施报价与我方可达净额均 UNKNOWN；免费数据不等于总执行成本为零。
- 负结论可接受且预期；建议两链低成本待命、待一级裁决，不以 100 USD/day 阈值关闭。
- 所有公式、UNKNOWN、抽样分母、source URLs 与产物路径见 `RESULT.json`；源冻结缓存未改写。
- 本线交付 commit SHA：`d9dd5238d17aad30275052d993e2e7ad5823649d` (`fix(cosmos): enforce evidence-based strict cycle accounting`)。
- 提交后核验：`git status --short --branch` 输出 `## nevm/n015-cosmos-luna`，工作树 clean；本轮仅提交上述 N015 自有路径。
