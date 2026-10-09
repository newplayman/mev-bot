# T000 接手只读对账（2026-10-09 UTC）

以下为本轮实际命令输出摘录；不包含 RPC 查询、真实广播或进程变更。

```text
$ printenv T2_NAME
liq
$ git branch --show-current
claude/onchain-arbitrage-research-b5afe3
$ git rev-parse HEAD
2894abdf30bb682db739b96084a6c1ef51c630fa
$ git status --short
?? ops/t2/liq/SESSION_ID
$ ps -p 24301 -o pid=,stat=,etime=,comm=
24301 SN   48:48 /Library/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python
$ cat /Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/heartbeat.json
{"t": 1791531935, "loops": 23, "pid": 24301, "started": 1791529114, "expires": 1792133914}
$ date -u -r 1791531935 '+%Y-%m-%dT%H:%M:%SZ'
2026-10-09T07:45:35Z
$ date -u '+%Y-%m-%dT%H:%M:%SZ'
2026-10-09T07:47:22Z
$ ssh -i ~/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 ubuntu@3.18.104.246 'hostname; uptime'
ip-172-31-33-161
 07:47:26 up 13 days, 14:06,  3 users,  load average: 0.00, 0.00, 0.00
exit_code=0
$ forge --version
forge Version: 1.7.1
Commit SHA: 4072e48705af9d93e3c0f6e29e93b5e9a40caed8
Build Timestamp: 2026-05-08T07:54:31.470926000Z (1778226871)
Build Profile: dist
$ printenv TMPDIR CARGO_TARGET_DIR
/Volumes/My Passport/Local-Migrations/codex-t2/tmp
$ ls -ld /Volumes/My Passport/Local-Migrations/cargo-target-liq
ls: /Volumes/My Passport/Local-Migrations/cargo-target-liq: No such file or directory
```

已读：本线 PROTOCOL、ROLE、两份 SPEC；研究仅取 T8 §0/1/2/4/6/7/9、T5 §2、T9 摘要及 Part B 汇总/判定/风险、T6 Q2。
通用协议也已核对；本轮仅接手核实，无执行器派发。INBOX 的 T-001 已登记，受本轮用户“然后停下等待”约束，未启动。

## 接手刷新（2026-10-09 13:01Z）

```text
$ git branch --show-current
claude/onchain-arbitrage-research-b5afe3
$ git rev-parse HEAD
27723e52d1b82f69398bdbf2a6c0e9ffb4b2cdd0
$ git status --short
 M ops/t2/liq/SESSION_ID
$ ps -p 24301,92879 -o pid=,stat=,etime=,comm=
24301 SN   06:02:26 /Library/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python
92879 S    01:26:11 bash
$ cat /Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/heartbeat.json
{"t": 1791550700, "loops": 177, "pid": 24301, "started": 1791529114, "expires": 1792133914}
$ date -u -r 1791550700 '+%Y-%m-%dT%H:%M:%SZ'
2026-10-09T12:58:20Z
$ date -u '+%Y-%m-%dT%H:%M:%SZ'
2026-10-09T13:01:00Z
$ ssh -i ~/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 -o ConnectionAttempts=1 ubuntu@3.18.104.246 'hostname; uptime'
ip-172-31-33-161
 13:01:03 up 13 days, 19:19,  6 users,  load average: 0.17, 0.13, 0.10
exit_code=0
$ forge --version
forge Version: 1.7.1
Commit SHA: 4072e48705af9d93e3c0f6e29e93b5e9a40caed8
Build Timestamp: 2026-05-08T07:54:31.470926000Z (1778226871)
Build Profile: dist
$ printenv TMPDIR CARGO_TARGET_DIR
/Volumes/My Passport/Local-Migrations/codex-t2/tmp
```
