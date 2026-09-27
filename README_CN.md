# RH ATOMIC_TURNOVER_SHADOW v1.1

**多RPC / Rust / 数据库 / 面板 / 代码骨架交付包**

这是基于用户提供v1.0手册的增补版。已加入按能力、账户配额、限流域和固定区块调度的多RPC设计。所有经济目标和证据门禁保留，不增加交易/签名/付费授权。

## 先读什么

- **`docs/HANDOVER_CN.md`：运维交接手册（R19），当前状态的唯一入口——主机与角色、每日运行节奏、有效样本口径、微实盘门槛、已知问题、交接检查清单。新接手的人请从这里开始。**
- `07_IMPLEMENTATION_STATUS_CN.md`：顶部"R14–R19 状态"一节按领域汇总现状与 PR 号；其下内容为历史记录（另一条 Rust 引擎路线）。
- `docs/DECISION_GATE_NOTES_CN.md`：`DECISION_GATE.json` 现状判词与 S1–S3 需要产出的证据。
- `docs/r18/DISPATCH_R18_CN.md` + `deploy/R18_RUNBOOK_CN.md`：R18 派发任务与逐条运维命令。
- 以下为早期 v1.0/v1.1 规格文档，描述的是另一条已搁置的 Rust 引擎路线，仅作历史参考：`01_DEVELOPMENT_SPEC_CN.md`（§19多RPC，§20技术栈，§21面板）、`02_ACCEPTANCE_SPEC_CN.md`、`05_RUST_DATABASE_ENGINEERING_CN.md`、`06_DASHBOARD_API_SPEC_CN.md`、`03_AGENT_TASK_CN.md`。

## 交付状态

**本地离线引擎已编译测试，正式市场采集/真实 Nitro/真实四品牌/168h 未运行或未实现。** 绝非 FULL_IMPLEMENTATION。**当前测试通过数量以 CI 为准（`.github/workflows/ci.yml` 的实际运行结果），本文档不再列出固定测试计数——固定数字会随每次 PR 变化而过期，历史上已经出现过写死的计数落后于实际代码的情况。** 需要确认某次改动是否通过全部测试，请看该 PR 对应 CI run 的结果，不要依赖本文档里的旧数字。正式外部依赖、真实多源 Nitro Feed、四品牌 AMM 链上合约部署及 168 小时连续观测未运行或未实现，非 DEMO profile 的 CLI 命令严格拒绝并退出非 0。已有 Python 离线验证见 `PACKAGE_VALIDATION.json`。

## 快速预览与构建

直接打开`ui/demo.html`查看离线合成面板，无需key、无需RPC。页面不是RH市场数据。

具备Rust工具链的主机上，在项目根执行：

```bash
python3 -m pip install -r requirements-dev.txt
python3 tools/validate_package.py
bash scripts/bootstrap_build.sh
bash scripts/run_demo.sh
```

构建后的Demo网页在`http://127.0.0.1:8787`；只读，不启动collector。首次bootstrap会取依赖、生成Cargo.lock，必须审核并固定toolchain后才可正式验收。推荐Ubuntu24.04本地SSD，4核8–16GB作为小范围实验起点；不是全链容量保证。

`config/providers.example.toml`仅供有限链身份预检，所有真实端点默认disabled，网络双开关默认false。`config/full_research_plan.example.yaml`是完整目标契约，不是当前Rust可执行配置，不能直接交给骨架collect。

## 关键更正

当前Alchemy普通WS按0.04 CU/byte计；此前聊天中的0.0002错误。多Key不复制账户额度，不同服务商CU不相加；Quicknode实际免费额度、Chainstack RH能力及所有账号余量仍须在用户账户上验证。不能承诺“3个key一定跑完整RH”。

## 文件可信度

`baseline/v1.0_original_CN.md`原样保留；`CHANGELOG_CN.md`记录变更；`SHA256SUMS`是本包文件摘要。没有真实key、钱包、编译产物、真实行情或用户账户数据。
