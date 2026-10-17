# T665 Ohio cursor 只读预检准备稿（待 T1 审）

## 入口判断
`r7_batch.py --mode readonly` 不是 cursor-only 入口：它先启动 `ReadonlyObservation`，随后要求 config、evidence manifest、inputs、ledger/lock、review bundle，并刷新 RPC authority/coordinator 后才进入 `StartupCursor`。因此不能用现 CLI 做独立 cursor 性能预检，也不能以此触发 genesis 或 sender。

## 最小 harness 范围
供 T1 审批后新增一个 ≤200 行、≤12KB 的 `readonly_cursor_precheck.py`；只导入冻结版 `r7_batch` 的 `load_cursor_policy`、`StartupCursor`、`BatchFailure`。接收 `--journal`、`--producer-journal`、`--producer-run`、`--policy`、`--audit-output`；验证三条路径对应关系与 Linux clock basis，使用生产策略上限，单次 `StartupCursor(..., test_fixture=False)` 上下文进入并退出。只输出 JSON 摘要（bytes/lines/prefix SHA/elapsed/ru_maxrss/rc），不调用 `records(follow=True)`、CLI `main`、RPC、Coordinator、sender、bootstrap 或 genesis。捕获原始 stdout/stderr/rc。

## 有界输入与副作用边界
输入仅为一次调用时指定的实际 events 文件；cursor 以同一 `O_RDONLY|O_NOFOLLOW` FD 固定 `fstat` 快照长度，只扫该长度，追加数据不追读；同时验证同 run 的 producer journal 与 dev/inode。拒绝超过 2GiB、2,000,000 行、单行 2MiB 或 10,000,000,000ns。不会修改源 FD 外的内容、源文件 offset、mtime、账本、钱包锁或 STOP。审计输出会在本地 T665 OUT 用 `O_EXCL` 新建并 fsync；其具体路径及是否允许创建必须由 T1 审批。无 key、签名、广播、RPC/网络。

## argv 草案（路径由 T1 在一次只读预检前确定）
```sh
python3 -I "$T665_HARNESS" \
  --journal "$OHIO_RUN/nodestate-events.jsonl" \
  --producer-journal "$OHIO_RUN/nodestate/nodestate-would-send-journal.jsonl" \
  --producer-run "$OHIO_RUN" \
  --policy "$T665_LOCAL_POLICY_JSON" \
  --audit-output "$T665_OUT/ohio-cursor-precheck-audit.jsonl"
```
环境变量必须由审批后的启动 shell 从现有部署路径填入；当前证据未提供 Ohio 实际日志路径，不能把上面模板称作可直接执行的精确实机 argv。下一步应先由 T1 审 harness 源码、实际路径及 local OUT 写入，再单独批准一次只读预检；这不构成 genesis/ART/生产执行批准。
