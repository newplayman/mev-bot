[DONE] T665 本地交付完成；生产状态仍 NOT_READY。

- 冻结基线：直接从 T651 candidate/src 复制 37 个非 test-artifacts 文件；仅 `r7_batch.py` 与 `test_t638_startup_bootstrap.py` 改动。SHA/diff：r7 `7bad6e9e…36f46` → `f52f8795…27d7`；专项 test `3f34a75b…0df3a` → `56e3ce2f…a68e1`；详见 `SOURCE-MANIFEST-T665.json`、`T651-CURSOR-ONLY.diff`。r7 扫描上限改为 2GiB/2,000,000 行；schema 同步；10s、2MiB 单行、只收紧规则保留。
- 真实合成容量：first10 源 10,972,066B/6,671 行/SHA `dfea1b7c…f98ba`；沿 T651 canonical-row 周期 clock/block 平移生成，文件完整 LF，147,639,088B/89,583 行/最大行 9,194B/SHA `c48da411…b1cef9`。生成 3.413s、ru_maxrss 145,555,456B；生成与扫描独立记录见 `data/`。
- 专项命令：`python3 -m pytest -q -s candidate/src/test_t638_startup_bootstrap.py -k 't665_resource_policy_exact_ceiling_and_tightening or t651_100mb_real_cursor_measurement_and_resource_stops'`；6 passed。原始 stdout/stderr/rc：`pytest-cursor.*`；各子进程原始记录及真实 audit：`commands/`。
- 未替代解析器的 StartupCursor 实扫 147,639,088B：798,273,000ns，ru_maxrss 74,301,440B，PRE_ADMISSION_UNATTEMPTED 后 CURSOR_READY，前缀 SHA 相同，0 submit。128MiB、少 1B、少 1 行及 1ns 截止均按预期拒绝；策略配置正好到 2GiB/2,000,000 被接受，超额策略被拒绝；未分配 2GiB fixture。
- 非本机性能：仅 Mac 离线结果，不代表 Ohio PASS。9pins 文件 SHA `2aa27540…ecfa02`；其余冻结源码均与 T651 字节一致；bootstrap 文件未改。300ms `MAX_PRE_SIGN_AGE_NS`、20 次批次 cap、T651 dual-clock follow 逻辑均未改。
- 实机前置：当前 CLI readonly 会启动 observation、读配置/证据并触及 RPC authority/coordinator，故无安全独立入口。只准备了最小 harness 范围和 argv 模板：`OHIO-CURSOR-PRECHECK-PREP.md`。Ohio 真实日志路径未在本地证据中出现；未 SSH、未执行实机扫描、未生成 genesis/ART。T1 需先审 harness、实机路径与本地审计 OUT 写入，再批准一次只读预检；之后仍须按既定依赖完成独审、genesis 审定和资金终审。
- 安全边界：0 SSH/RPC/生产写/key/签发；无 ledger/nonce/资金改动。旧 ROOT 与三旧稿保留。
