[DONE] T669 — 最小 RE2 hex 修复已交付；COMPONENT_PENDING_REVIEW

ROOT：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t669-re2-hex-minimal-offline-luna-high-20261017T001243Z/evidence`。所有产物仅在该 OUT 与同级 TMP。

## 修改与故障证据
- `token_storage_tracer.js` 仅将 hex 校验换为 `h.length === 2 + bytes*2` 的显式长度检查及固定 `^0x[0-9a-f]*$`；精确保留 lower-case 归一化、`0x`、非法 hex 拒绝和精确长度。旧 SHA `6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f`；新 SHA `88eb2787a4fb85e51bc134845669637436a7eb4aeb901cb5990ed61e0a9ed2c2`。
- `remaining5_reader.py` 按原字节复制，SHA `1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee`。`test_remaining5.py` 定向加测后 SHA `f46719250d581a2bc4fc18980ddca61e885a5704cc5605befa1f38b31ce745e5`。最小源码 diff：`DIFF-T669.patch` SHA `179e3eae1b2b3c8fa65cd9208ea94ef35806759d452d51d3c9545679ad772ee4`。
- T668 原响应只读副本 `fixtures/t668-5690-6313-debug_traceCall.json` SHA `ffb631773a9a98165f8520f321e947c56bb7a990cebcf212082478a1be47e2db`；原 request SHA `fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10`。原 response 的 160 个 diagnostic 均为 RE2 拒绝 `^0x[0-9a-f]{2440}$`；不是正常 storage 事件超量证据，也不能据此推断链上税或 slot 完整性。

## 专项测试
- Go 1.25.4 标准库 `regexp`（RE2 语法）实际编译验证旧 `{2440}` 返回 `invalid repeat count`；新固定表达式与显式长度检查通过 1220/1348/1536B、短/长一字节、非法 hex、前缀、非 ASCII、大小写及 0/20/32/64B 边界。唯一额外 helper `re2_hex_compat_check.go` SHA `cc706c4895372cbd99785ec86ffc6e61b3096a2cd4e49c944f7851fbfc99f358`，无外部依赖。
- Python 定向 hex/真实失败 fixture 测试另覆盖 Buffer 要求长度不匹配、1536B input 上限及 1537B 截断；Node socket/HTTP 入口已阻断。官方 API shim（13 checks）与原真实 61 帧回归通过。没有全量重跑旧套件。
- 命令 stdout/stderr/rc 留存于 TMP：`t669-go-re2.{stdout,stderr,rc}`（0，stderr 空）；`t669-targeted-final2.{stdout,stderr,rc}`（0）；`t669-api-shim.{stdout,stderr,rc}`（0）；`t669-real61.{stdout,stderr,rc}`（0）。Go 输出称 26 项 RE2 边界通过。测试首次从错误 cwd 启动导致 ImportError（rc=1），后在 OUT cwd 正确重跑通过；失败日志也保留为 `t669-targeted.{stdout,stderr,rc}`。

## 离线请求冻结
- 已复制 T655 包的 T640 原 inputs/index/五旧 body，原 INDEX SHA `0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2`；明确 unset `T653_FIXTURE_ROOT` 后由本 ROOT 的真实 `reader.load_plan()` 派生五个完整 body。输出与校验日志：`t669-load-plan.{stdout,stderr,rc}`，rc 0。
- 新 body：6310/62B `197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a`；6311/85B `b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f`；6312/62B `1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937`；6313/20699B `27a6c252c576875519092334edf926c6480b1e69c9b06866d4ad6a11d8402abb`；6314/88B `c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45`。完整文件在 `derived-requests/`。
- 审计证明原/new `params[0]` tx（2569B）和 `params[1]` N anchor 相同，且另外四个 body 与旧 body 逐字节相同；因此 calldata/owner/EXEC/value/minProfit 均未改。N=90211074、N hash `0x1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895`、timeout=5s、无 override。
- `APPROVAL-CONTRACT-UNAPPROVED.json` 保持 `approved:false`；contract canonical SHA `cf4ec21011833487824b63472e0d3b774535c36aa665d0925e1a1cc8bfce1c08`。请求只供审阅，不代表可执行；reader 仍锁旧 27 起点，而 T668 carry 原件保持 63 行/31 attempts（SHA `c32755023d701b14c07a53ee0275d20c9b7205ebf7963e7fbac1e0c82f88143f`）。未改 carry、caps、许可或计数，也未生成 true 许可。
- `MANIFEST-T669.json` 记录源/fixture/body/helper/测试哈希。仅离线内存测试，未调用 RPC、SSH、真实 HTTP transport 或 CLI `--run`；作者未作独立审查，等待新 sol 逐 SHA 复审。
