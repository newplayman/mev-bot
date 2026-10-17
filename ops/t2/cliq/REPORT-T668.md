[ESCALATE] T668 获批目录/原许可创建成功；余5唯一run在第4条UNKNOWN停，4组raw已保全

固定父链dev/inode/uid按00:04:09裁核同，dir_fd仅mkdir approvals0700/fsync成功；随后3359B/SHA3dd766534a0882438ca9aa0c4da626f41d7651cc0b08e8065ad9897a048806fe原许可O_EXCL/0600/fsync/读回核同。00:06:16.485389Z与.706460Z各rc0。旧T666失败原件保留。
按c009981a step4精确argv，只把无效占位替完整SHA，保留env -u T653_FIXTURE_ROOT，唯一run于00:06:18.033681Z rc2：trace_truncated_error_or_unknown_stop。6310..6313各一次，6314未发，未重试/补发/换路。
实际trace first diagnostic是SyntaxError: Invalid regular expression (re2): ^0x[0-9a-f]{2440}$；最终events160/frames0、truncated=true/errorSeen=true/finalStateCoverage UNKNOWN，不能当有效存储/余额证据。详细原文TRACE-FIRST-DIAGNOSTICS.json，未自行改tracer或再请求。

4组req/resp、许可及完整carry从既有文件只读收回，archive SHA4edf4605a60b43bab1b28a3ac10386950b0d74b9d8b6129c6791a7e254e67241/102400B；10文件逐SHA/id原件可核。实际6313 request SHA fedb1292原值，5th request/response均不存在。carry前55行逐字=aa312fc2，完整hashchain0差；后63行/31次/logical6313/raw5690/payload3903488，文件SHA c32755023d701b14c07a53ee0275d20c9b7205ebf7963e7fbac1e0c82f88143f，尾rowSHA c198bfd09cac488df469fcb4cec8c2ce5a3cadc532e6912bafe12bf2bebb2597。
完整UTC/argv/stdout/stderr/rc/前后SHA与raw在 `ops/c2/liq/t668-corrected-approved-parent-create-and-five-once-20261017T000609Z`，原批准JSON字段/时间未改。

仅历史诊断；未形成税资格/资金ACCEPT。按遇错停已停止，不支出余下1、不扩大cap/重置diag，不删除部分文件。后续若修实际RE2兼容性，仅先离线方案/回归待本级裁，绝不自行再RPC。
