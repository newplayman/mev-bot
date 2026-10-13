[DONE] T-027 C020 live-config 只读演练

- 新机 `ip-172-31-17-139`；workspace `/home/ubuntu/ohio_research/c020-rehearse-20261012T1903Z/workspace`，venv `/home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python`，PYTHONPATH 指向同一 workspace，`PYTHONDONTWRITEBYTECODE=1`。
- C028 generator 产出：`/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/output/fund-config-batch1.json`，SHA256 `78ea024a4925742edd66f6a635ca6074b261bb0209298f14867ebcc40c03c3ad`；状态 `CONFIG_CREATED_NOT_ACTIVATED`，batch1/feed/rh_official/0ms/20。凭证仅为文件引用。
- 对应 live controller config：`/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/output/c020-live-controller-config.json`，SHA256 `17458b496abc5aefc082857c9a12f79cd95dd4c874b5c7f61fa7ddd4be859b74`。生产锁绑定 `/home/ubuntu/ohio_research/liq-feed.lock` 与 `/home/ubuntu/ohio_research/probe-wallet.lock`。
- 与 T-025/T-026 rehearsal config 逐键比较：仅 7 个路径键变化：`feed_lock_path`、`wallet_lock_path`、`shared_budget_ledger_path`、`record_root`、`preflight_proof_path`、`notify_spool`、`fund_config_path`；其余配置值完全相同。C028 输出和输入均留在 T-027 新暂存目录。
- stage-budget：PASS；今日 `$0`，累计 `$0.0627742242384663010`。
- 原地 `--rehearse`：首轮误传 C033 gzip 回放夹具，loopback 初始化因格式不符退出；未触外网/feed/生产锁/key。按 manifest 改用真实 JSON golden fixture `fixtures-c024-golden-event.json` 重跑成功：`REHEARSAL_READY`，29/29 PASS，external feed network=false，key_opened/signing/broadcast=false；stop at `execute_fund_subrun`。日志 SHA256 `2e374c115dcbc948dab22f5eb74f00c7b185a9c7f7d9b1e301e247afed0c23af`。
- 只读预飞：rh_official pending/latest `256/256`，canonical/rh_official chainId 4663；共享 journal SHA 前后均为 `1587022bee2d5189e8a3b12a7d9da6688b2d77a76686b50284658ed00bece00c`。官方 feed 未连接；既有长录制保持运行：root-launch PID 1137834、runtime PID 1137836、R040 PID 1264658。
- 若后续激活接管，live config 的录制目录为 `/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/recording`；配置 `deadline_utc=2026-10-13T01:15:00Z`。控制器实现至少录 24 h，按演练时刻估算实际 `record_until≈2026-10-13T19:46Z`（激活时会以实际启动时刻重算）。T-027 未激活，因此该目录目前不是生产录制。
- R-046：这类 R046Recorder 元数据可直接用于关联 C020 探针 hash、feed seq/ordinal 与接收时间，分析到达顺序/时延；不能单独构成完整终判。当前终判草稿仍待 C017 10/12 盘中全管线结果和真实探针；C001 对手侧单窗结果已指出 trimmed `$35.7/天`，但局限含仅 0.92 天窗口。
- 未停录制、未连接官方 feed、未加载 key、未签名、未发送。本轮完成只读预演，无待批动作。
