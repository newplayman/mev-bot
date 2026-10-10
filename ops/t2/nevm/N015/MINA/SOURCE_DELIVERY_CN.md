# N015 MINA 任务交付说明

## 1. Git 状态与提交分支
- **分支**：`nevm/n015-mina`
- **工作目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-mina`
- **缓存目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/MINA/20261010T232840Z`（单次回溯落盘 < 10MB，严格 <= 2GB）

## 2. 失败证据与判据修复清单
1. **Gross 出/入分离与 Native Fee 独立核算**：
   - 严禁净余额更新（net balance updates）替代实际出入；
   - 严格核查同一 feePayer/owner 下资产 A 的实际 gross 支出与 gross 回收，要求 `gross_recovered > gross_spent`。
2. **DEX 真实多池成交要求**：
   - 必须包含 >=2 个真实 DEX 池的交互证明；
   - Lumina/MinaSwap 等在主网冻结窗口内均无活跃且可执行的链上交易对成交。
3. **退化判据（DEGENERATE）与 UNKNOWN 裁决**：
   - 在连续 25 个区块（覆盖 ~75 分钟，高度 561532~561556）中，共记录 60 笔 `userCommands`，`zkappCommands` 为 0；
   - 样本量 $n=0$ 触发退化判据（DEGENERATE），严格排除出总判，不因局部抽样 0 笔而妄断全网套利为 0；
   - 严格循环笔数、我方可达日净利均严格标为 `UNKNOWN`。
4. **合成用例覆盖**：
   - 构建 1 个正例（双 DEX 池闭环获利）与 4 个负例（单 DEX、不盈利、中间代币泄漏、执行失败），全变量驱动断言。

## 3. 交付产物路径清单
1. **数据采集与核验工具**：
   - `tools/onchain_research/n015_mina_collector.py`（~1h 冻结窗口区块抓取、落盘 HTTP 元数据、严格门禁判定）
   - `tools/onchain_research/n015_mina_test.py`（自动化核验套件：合成用例、缓存完整性、JSON Schema 校验）
2. **研究报告**：
   - `docs/onchain-research/nevm/N015_MINA_CN.md`（<= 40 行简报，实际 26 行）
3. **结构化产物**：
   - `ops/t2/nevm/N015/MINA/RESULT.json`（结构化数字、scope、UNKNOWN、公式、端点）
   - `ops/t2/nevm/N015/MINA/PROPOSED_ROW.json`（拟新增分类行）
   - `ops/t2/nevm/N015/MINA/DELIVERY_CN.md`（本交付说明）

## 4. 测试命令与实际输出
- **执行命令**：`python3 tools/onchain_research/n015_mina_test.py`
- **执行结果**：全部断言通过（EXIT CODE 0）。
