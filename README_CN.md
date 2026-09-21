# RH ATOMIC_TURNOVER_SHADOW v1.1

**多RPC / Rust / 数据库 / 面板 / 代码骨架交付包**

这是基于用户提供v1.0手册的增补版。已加入按能力、账户配额、限流域和固定区块调度的多RPC设计。所有经济目标和证据门禁保留，不增加交易/签名/付费授权。

## 先读什么

- `01_DEVELOPMENT_SPEC_CN.md`：完整开发规格，§19多RPC，§20技术栈，§21面板。
- `02_ACCEPTANCE_SPEC_CN.md`：原验收与新增MRP/ENG/UI测试矩阵。
- `05_RUST_DATABASE_ENGINEERING_CN.md`：栈、11类表、运行与代码规范。
- `06_DASHBOARD_API_SPEC_CN.md`：页面字段、只读API、空值与演示隔离。
- `07_IMPLEMENTATION_STATUS_CN.md`：哪些源码已给、哪些未实现。
- `03_AGENT_TASK_CN.md`：交给开发Agent继续推进的任务书。

## 交付状态

**本地离线引擎已编译测试，正式市场采集/真实 Nitro/真实四品牌/168h 未运行或未实现。** 绝非 FULL_IMPLEMENTATION。本地已就绪 Rust 1.98.1 工具链，全部 113 项 Rust 单元、契约与审计回归测试（1项 store 单元 + 63项 ATS 与 V2 审计回归 + 35项契约 + 14项引擎集成）、41 项离线契约与模式测试均已通过。正式外部依赖、真实多源 Nitro Feed、四品牌 AMM 链上合约部署及 168 小时连续观测未运行或未实现，非 DEMO profile 的 CLI 命令严格拒绝并退出非 0。已有 Python 离线验证见 `PACKAGE_VALIDATION.json`。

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
