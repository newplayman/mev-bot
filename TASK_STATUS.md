# TASK_STATUS: T-007 影子实验扩展池准备与工具链交付

状态：`[DONE]`
更新时间：2026-10-08T14:45:00Z
执行角色：无人值守三级 agy (Mac 工作树 / 本机执行环境)

## 1. 任务完成度核查清单

- [x] **SCOPE 1：输入源读取与基准锁定**
  - 读取 `INBOX.md` T-007、`REPORT-T018.md`、`SHADOW_FILLSIM_R2_CN.md`。
  - 锁定 T018 块末 no-live 二进制 `9c6884f0` 系（SHA256: `8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab`）。
  - 拒绝 legacy 对照，基线直接采用当前 watchlist (3023池)。
  - 严格剔除旧 bare 8547/2s 护栏，规范本线健康护栏（18600 gate / fresh<=1s / lag>1s停 / P4停 / root>85停 / WS 8548）。

- [x] **SCOPE 2：生成 Sequential 实验包**
  - 动态计算集合差：baseline 3023池，whitelist 3674池，真实差集 736池（非硬编码）。
  - 补集池严格分类：成功解析支持 78池，源缺失 658池。
  - 构造扩展并集 watchlist（3101池 = 3023 + 78），参数与基线完全一致。
  - 机器监督器支持组间串行、nice 19、单组互斥、>=3600s 有效影子时间门禁、断联守护。

- [x] **SCOPE 3：实测测量与收益分析模型**
  - unsigned 已构建候选在 quoteBlock+1 / +2 末态 executor eth_call 模拟。
  - 严格 ABI/事件解码（ArbExecuted 4 words, ArbSkipped 3 words）。
  - 明确“unsigned plan 代理”，不宣称净 EV 保证。
  - 区分 built/unbuilt/missing/error/Executed/Skipped，seen 终态全覆盖。
  - q+1 与 q+2 情景互斥不相加。
  - 跨块持续机会去重显式，支持独立切分补集贡献。
  - 执行 gas 未知标 UNKNOWN，不假定为 0；空转成本按 9.3e-7 ETH 独立核算。

- [x] **SCOPE 4：安全 Review 与自动化测试**
  - 编写 `SAFETY_REVIEW.md` 与 `README.md`。
  - 自动化测试覆盖集合差、监督器自检（last-child-nonzero、3599s 拒、3600s 边界、护栏）、事件解码、动态拼装结论、无形容词、DEGENERATE 标记。
  - pytest 7/7 全部 PASS。保留 fixtures，无任何文件删除。

- [x] **SCOPE 5：代码提交与交付产物**
  - 产物写入 `B/ops/t2/census/T007_shadow_expansion/`。
  - 交付只读预飞探针与精确执行命令。
  - 不私自访问节点或盲起服务，待后续三级验收后在 node 起 own 研究。

## 2. 交付产物路径

- 实验配置包清单：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/bundle_manifest.json`
- 安全审计文档：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/SAFETY_REVIEW.md`
- 使用与执行命令说明：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/README.md`
- 节点预飞探针脚本：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/preflight_probe.py`
- 工作树工具与测试源码：
  - `tools/chain_census/t007_shadow_expansion_inputs.py`
  - `tools/chain_census/t007_shadow_expansion_supervisor.py`
  - `tools/chain_census/t007_shadow_expansion_fillsim.py`
  - `tools/chain_census/t007_shadow_expansion_analyzer.py`
  - `tools/chain_census/t007_shadow_expansion_probe.py`
  - `tests/test_t007_shadow_expansion.py`
  - `docs/T007_SHADOW_EXPANSION_PREP_CN.md`
  - `T007_SHADOW_EXPANSION_PREP_CN.md`
  - `TASK_STATUS.md`
  - `delivery.json`
