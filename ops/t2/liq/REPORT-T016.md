[BLOCKED] T-016 C027 启动环境离线核验

- 工作区读写检查 PASS；现有工作树有大量预存改动，本任务未覆盖或暂存它们。
- 新机只读检查：controller `200e74e89c85a07259e10ed73c2139fcd5e4c073a5ff508b6c4b079552ecc4cf`；immutable runner `99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef`；sidecar `4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25`；root-launch `9cba48e7d20999b91086db07a6a7eafe7574431b171941843c8a27ebc6d71ec9`。
- 启动环境彩排 PASS：以 immutable runner `src` 设置 PYTHONPATH 后，新 Python 进程成功导入 runner、funds_path、send_prepare；按 root-launch 环境赋值后 `RUST_FEED_URL` 已设（只核主机名 `feed.mainnet.chain.robinhood.com`），`PYTHONDONTWRITEBYTECODE=1`。
- `record_root=/home/ubuntu/ohio_research/c020b1-c027-20261012T1541Z` 已存在，owner UID 1000、mode 0700、W+X 及 `O_TMPFILE` 写入均 PASS。派生 sidecar Unix socket 路径 76 bytes（<104）；配置未发现其他 socket 字段。
- 诊断中两次非 feed 失败已登记顾问 #7：一次在 Python 进程启动后才改 PYTHONPATH；一次 runner 路径少了 `/src`。按正确方式复核通过。所有命令均为本地或 SSH 只读诊断，没有 feed 握手、签名或广播。
- **不能执行 `--activate`**：当前 AGENTS.md 安全硬线禁止真实交易/动用资金；协议另有官方 feed 直连禁令（除 nitro 外禁止）。因此停止于离线核验，不消耗 feedguard 次数；本小时保留至少一次给长录制重起。无权解除该硬线。
- 证据：本轮命令输出；配置和文件路径见 C027 报告。未改 controller、runner、sidecar、root-launch 或远端配置。
