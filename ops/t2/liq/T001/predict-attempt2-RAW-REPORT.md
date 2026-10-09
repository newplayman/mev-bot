# L1-02 wsNET 清算时间预测器二次修复报告 (predict-REPORT)

- **状态**：[DONE] 原位修复完成，离线验证通过；真实历史回测与采样未运行 (NOT_RUN)
- **分支/工作树**：`liq/l1-predict` / `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-predict`
- **commit SHA**：`c2569bb5d60212f13c4b2079e6d0a9538f0d2bda`；提交后 `git status --short --branch`：仅 `## liq/l1-predict`（清洁）。
- **指标撤销声明**：`REJECTED_PREVIOUS_METRICS`。撤销初次交付 3894ef03 的“11/11 准确度 100%”及“frozen 证伪”虚假结论；原 fixtures 存在使用后见 pos_Bm1、伪造 block_hash 及硬编码 mkt 数据的因果性倒置错误。
- **精确 TWAP 与利息数学**：
  1. 彻底删除编造的 `-0.000005` 线性漂移斜率；对齐 `t8_shadow.py`/`t8_q2b_rev.py` 观测点分段线性插值，无观测点不编造外推。
  2. 实现 Morpho Blue 官方 `MathLib.wTaylorCompounded` 纯整数三阶泰勒展开，完全摒弃 float exp 模拟。
- **接口与 Schema 适配**：
  1. 实现 `format_t8_predictions_row()`，完全兼容 timer 既有 T8 `top[]` schema（`market`/`S0`/`t`/`top[u,T,kind,debt_usd]`）。
  2. 预言机 Revert 严格输出空 `top: []` 与 `oracle_revert_now: True`，无虚假预测；seize/repay 输出真实单位与资产地址。
- **RPC 限流与多进程共享**：
  1. `MultiProcessTokenBucketLimiter` 默认 `max_burst = 1.0`（strict single token，零突发）。
  2. 基于 `fcntl.flock` 跨进程文件锁共享统一 RPS 预算；离线模式（`offline_mode=True`）硬编码保护。
- **离线测试与原始证据**：
  1. 命令：`export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq" TMPDIR="/Volumes/My Passport/Local-Migrations/codex-t2/tmp" && pytest -p no:cacheprovider -v tests/test_liq_wsnet_predict.py`
  2. 结果：11 passed in 0.01s，exit code 0。覆盖未来泄漏拦截、假 hash 拒绝、缺失 B-600 槽位拦截、无随机漂移、整数泰勒利息等。
  3. 测试日志：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-predict-fix-pytest.log` (SHA-256: `fd24b24909ee2bfeea8ae634a486c7049d5ab54a0d4cf1c440cdab18ccf7d2c2`)。
  4. 评估日志：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-predict-fix-evaluate.log` (SHA-256: `d1d8c2adfec8977d4f5d05a30726b3184f8c87d609a9c9e0a2532c1cc9f604b0`)。
  5. 详尽 RAW 报告：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-predict-fix-RAW-REPORT.md` (SHA-256: `71b83a0758f4d889d41d33884969b1d62dc6c03acc13d810bab20e1380413e30`)。
- **未运行与限制 (NOT_RUN / UNKNOWN)**：
  1. 真实历史回测状态：`NOT_RUN`。因现有离线日志缺乏完整的 B-600 槽位快照，系统拒绝伪造回测，记录标记为 `INSUFFICIENT_HISTORICAL_SNAPSHOT`。
  2. 本地夹具均标记为 `SYNTHETIC_UNIT_ONLY`，严禁作为真实历史采样依据。
  3. 未连接真实 RPC/feed，未发起网络调用，未读取私钥。
- **风险与下一步**：
  1. 待父级统一分配真实 RPC 预算后，获取包含完整存储槽的 B-600 快照以进行真正的链上历史回测。
  2. 与 timer 及合约执行器完成真实联调测试。
