[BLOCKED] C027 续5：确认 RUST_FEED_URL 缺失候选，但 longrec 实际 cwd/继承环境未留证，按条件停

- 时间：2026-10-12；只读诊断新机 `18.188.1.151` / `ip-172-31-17-139`。未连接旧机，未启动长录制或 sidecar，未发起第二次 activate。
- C020 失败日志：`RuntimeError: sidecar startup failed: 1; Error: NotPresent`；sidecar segment config 的 `feed_url_env` 为 `RUST_FEED_URL`。
- C020 实际启动命令只显式设置 `PYTHONPATH`；本次 SSH shell 中 `RUST_FEED_URL` 与 `PYTHONDONTWRITEBYTECODE` 均 absent。recorder-pack `root-launch.py` 显式设置 `RUST_FEED_URL` 和 `PYTHONDONTWRITEBYTECODE=1`，再启动 `r046_runtime.py`。
- sidecar 参数对比：两边均以 `r040-rust-feed --config <绝对路径>` 启动，`feed_url_env=RUST_FEED_URL`、`record_only=true`、`liq-feed.lock`、duration 86400、默认 queue 4096；运行输出、socket/config 路径、lock fd 随运行实例不同。C020 额外设置 `user_agent=rh-feed/1.0`。长录制使用 R041 registry 路径，C020 使用已审 pack registry 路径。两种 runtime 源 SHA 不同：recorder-pack `4a7f70f0…`，C020 accepted runtime `95d2f868…`；未修改任一代码。
- 工作目录：C020 本次 SSH 启动未执行 `cd`，远端默认 cwd `/home/ubuntu`。recorder-pack `root-launch.py` 不设置 `cwd`，`r046-longrec-20261012T101310Z` 没有保存启动器/父进程 cwd；因此无法证明 longrec 实际 cwd 与 C020 一致。root-launch 还继承其父环境，longrec 的完整运行环境快照也未保存。
- 已确认 `RUST_FEED_URL` 是具体缺项候选，但无法排除 cwd/其他继承环境或 runtime 差异影响。续5要求差异不明即停；没有补变量/参数，也没有重试。
- 长录制继续保持停止。C027 batch1 未启动；没有新的 feed 连接、签名、广播或资金变更。前次 feed guard 2/6 和 300s backoff 不因本次只读诊断改变。
- 本报告已同步到 `REPORT-C027.md`；等待完整 longrec 启动环境/cwd 证据后再决定是否能按续5授权单次重试。
