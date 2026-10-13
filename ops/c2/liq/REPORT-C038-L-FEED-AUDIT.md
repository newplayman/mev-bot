[DONE] C038-L 今日 RH 断开去重审计与 Pathgate Timer 离线回归报告

## 一、授权与范围
- 算力授权来源：一级 11:24/11:54Z 指令；零生产动作，仅日志审计与离线核验；无任何生产改动/激活/签名。
- 外置证据目录：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c038-feed-audit-20261013`（详见 `EVIDENCE-SHA256.tsv`）。

## 二、今日 RH 主动断开去重统计与边界
- 覆盖窗口：2026-10-13T04:47:37Z 至 14:21:27Z（约 9.5h，段 `r046-segment-0001` 至 `0016`）。
- stderr 根因：`r046_runtime.py:367` 经 `_tail_error` 累积读取同一 `r046-sidecar.log`，日志重复出现系抓取旧 stderr，非新连接报错。
- 物理错误行：全天物理新增仅 5 行（外置 `r046-sidecar.log`，SHA `588b3db543aebae39c514511767847c5a1f38191a6573b04622ca599513e042a`，L01-L05；对应 `r046-gap-journal.jsonl`，SHA `9485d788cb31173c77fe78b44ea912236ff32c9f440f09ae61963b700b039ae6` 中 exit_code=1 的 5 行）：
  1. L01 (05:08:00Z): `Error: ConnectionClosed`（段 0001）
  2. L04 (06:28:12Z): `Error: ConnectionClosed`（段 0002）
  3. L19 (11:00:55Z): `Error: Io(BrokenPipe)`（段 0007）
  4. L42 (14:01:58Z): `Error: Io(BrokenPipe)`（段 0014）
  5. L45 (14:21:26Z): `Error: Io(UnexpectedEof)` 对端未发 close_notify 关闭 TLS（段 0015）
- 独立关闭事件下限与 UNKNOWN 边界：
  - 可证 RH 端主动关闭（Peer Closed）下限为 3 次（ConnectionClosed 2次 + TLS UnexpectedEof 1次；含 BrokenPipe 底层断开下限为 5 次）。
  - 精确总数 UNKNOWN：窗口内另有 10 次超时（L07/L10/L13/L16/L22/L25/L28/L32/L36/L39），因无抓包/TCP RST 证据，无法断定对端是否静默断开；禁止数 journal 行（47行）或填 0。
- 11:47/11:52 两次通知定性：非独立事件；11:47 (L28) timed out 触发 300s backoff (L29)，11:52 (L32) 重试再 timed out 触发 600s backoff (L33)；均无新 stderr，属连带超时。
- feedguard 计数：11:50Z 历史快照（`feed_conn_ledger.json`，SHA `ed4042a22e4c6c827f9526215bc8a096033f9263c2f8a42eb378ba994f148b89`，L01）滚动 1h attempts 为 4；14:21Z 当前活跃快照（`current_feed_conn_ledger.json`，SHA `5a648480f1234eb56022f6bc84aa05beb9dd6bbd85f79f1d08a51c0684e13605`，L01）滚动 1h attempts 为 2 (14:01/14:21)，consecutive_failures=0，open pid=2157994（`r046-runtime.pid`，SHA `c4a8f912455779d87227cbb6906abfcd66a9c56125e58e8677f0f1e5bbf2ca7c`，L01）；滚动 attempt 与全天累计断开数物理隔离；禁止因瞬时进程 0 推断 attempt 0，严禁手动重启。

## 三、Pathgate Timer Bug 离线回归核验
- Bug 根因：`ops/t2/liq/C038-L-PATHGATE-TIMER.sh:149-150` 在 Mac 以 `-f` 检查远端路径导致漏 scp，产生假阴性 BLOCKED。
- 既有真实输出：`/Volumes/My Passport/Local-Migrations/codex-t2/liq/C038-L-PATHGATE-20261013/remote-second.stdout`（SHA `3bf6124545717761708ebb75d226d374b8a04cfa81b17739faed5b8e9872606c`，L01）。
- 离线回归小工具：自有 worktree 新增 `ops/c2/liq/bin/c038_pathgate_summary_offline.py`，支持缺 JSON/破损/远端 rc!=0 严格 fail-closed。
- 离线回归结论：校验通过，产出 `pathgate-regression-summary.json`（SHA `726e9d5c586529843ee760c100631614aa2880ac80fdc3916253295d3e3aadcb`），映射 `PASS51/51/20/20/4833s`（rc=0, sign/broadcast/ext_feed=false）；本工具仅供离线回归，严禁视为生产修复。
