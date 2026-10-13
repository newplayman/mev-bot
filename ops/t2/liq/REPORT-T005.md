[BLOCKED] C020 批1未完成；C021 Mac 监督器已恢复

- 时间：2026-10-12 10:14Z。工作区读写正常；未暂存、未提交任何变更。
- 使用获准 R4 控制器 commit `8f67c603`，controller SHA256 `f7712a1f6a3098589056cf0d9db8b377c270516464aff91add98e77f51243c8a`；不可变 runner SHA256 `99f9b55042f9e6a3a1f4afb604cddc7bc5c275f6beecd1b9da4f5faed93b25ef`。
- `--verify-only` 仅选 `batch1`：20 笔 `rh_official`、延迟全 0 ms；输出 `network/key_access/signing/broadcast=false`。
- 首次激活在连 feed 前 fail closed：共用预算账本仍截至 10/11。按已接受 `r046_runpack stage-budget`（helper SHA256 `86af8bfaf8baf49faed3511bfc3441afc46845d8293e69ae7ffdae2ca8843aeb`）重算 10/12 账本，PASS；今日 $0，累计 $0.0627742242384663010。因 C006/C020 共用 journal 原先缺失，按排他创建空文件，未写入历史行。
- 新鲜预飞 PASS：chainId 4663，nonce/latest 均 256，`key_opened=false`。随后单连接运行 1800 秒；没有合格触发。日志为 30 次 `SIGNED` 缓存、30 次 `NOT_SENT_DISCARDED`（29 `presign_refresh`、1 `no_trigger`），0 `SETTLED`、0 unresolved、实际支出 $0。
- R4 按设计关闭本次 feed 并返回 `BLOCKED: accepted runner did not settle the full batch`；无 notify spool、无 batch2。C020 原始录制保留在 `/home/ubuntu/ohio_research/c020-r4-20261012T0818Z/raw/`（5 文件，10,722,471 bytes）。最终只读预飞 nonce 仍为 256；C020/feed 进程已退出。
- C021：归档旧状态 `C019-active-20261012T0530Z/supervisor-state.json.stopped-eprem-20261012T100942Z`；Mac supervisor PID 66995、独立 guard 66996、mirror PID 67215、bridge PID 67341，第二轮运行中；首轮均有 `NORMAL_DEADLINE`。Ohio supervisor/watcher 116901/608313 存活，watcher `stopped=false`、attempts/pending 为空；C109 预测文件 0 行、镜像 inode 2895564 延续。
- C021 bridge 回传已核：Ohio 与 Mac `events.jsonl` 均 8 行，末行 SHA256 `08917f8c2d9967cf27395f78ba8bd5e5945def5402c7c570f153ad207d084f18`；bridge offset/remote_size_seen 均 750，lag 0。
- 另观察到独立 `r046-longrec-20261012T101310Z` runtime+sidecar 正在运行；本任务未触碰。批1未完成，不自动重试，也未启动第二批。
- 执行器：codex（R4 激活及 C021 恢复）。
