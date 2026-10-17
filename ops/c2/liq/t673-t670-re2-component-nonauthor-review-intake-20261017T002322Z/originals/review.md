[DONE] T670 — ACCEPT_DATA_COMPONENT

接受范围：仅 T669 evidence 根目录内 SHA 绑定的最小 RE2 hex 数据诊断组件，以及 `derived-requests/` 五个离线审阅 body。无待补材料；不签发新诊断、RPC、生产税资格、完整 VM 覆盖、资金或实盘许可。

作者 ROOT：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t669-re2-hex-minimal-offline-luna-high-20261017T001243Z/evidence`。审查 OUT：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t670-t669-re2-hex-nonauthor-sol-high-20261017T001321Z/evidence`。仅在本 OUT 和本任务外置 TMP 写审查证据与编译缓存；作者 ROOT、T668 原件、旧失败和工作树全只读。

身份取自控制器 dispatch 原件：审查者 gpt-6.1-sol/high，实际 PID 47282；作者 gpt-6-luna/high，实际 PID 44173。审查进程的 ps 原件只见 47282 codex；未借 Go、Python 或 Node 测试 PID。T669 execution 与本控制器 old-execution 完全相同，作者 rc=0、退出 UTC 2026-10-17T00:16:59.726726+00:00，审查启动 UTC 2026-10-17T00:17:02.227643+00:00。serial-guard 等待 execution 文件后启动，并用 wait 记录退出，未见终止作者的路径。作者及审查 spec SHA 均与 dispatch 一致。

运行源与最小 diff 已独立按字节核验：tracer 第 21 行恰好一处变化，其余 tracer 原字节相同；reader 全文件仍为指定原 SHA。原 `.toLowerCase()` 第 20 行保留，精确 `2 + bytes * 2` 长度加固定 `^0x[0-9a-f]*$` 排除非法字符及错误前缀，对整数 byte 长度也保证偶数 hex 位。没有按长度生成重复次数。0/20/32/64/1220/1348/1536B 的边界未放宽。160 events、88000 retainedBytes、1536B 输入上限、实际 slot、DELEGATE、rollback、getOutput 逻辑未改；reader 的 carry_start、caps、方法、ID、5s、128KiB 全文件不变。独立 diff 见 `independent-tracer.diff`。

| 源文件（均相对作者 ROOT） | SHA256 |
| --- | --- |
| token_storage_tracer.js | `88eb2787a4fb85e51bc134845669637436a7eb4aeb901cb5990ed61e0a9ed2c2` |
| remaining5_reader.py | `1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee` |
| test_remaining5.py | `f46719250d581a2bc4fc18980ddca61e885a5704cc5605befa1f38b31ce745e5` |
| re2_hex_compat_check.go | `cc706c4895372cbd99785ec86ffc6e61b3096a2cd4e49c944f7851fbfc99f358` |

历史失败原响应与源 fixture 完全同字节：

- 原件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t668-corrected-approved-parent-create-and-five-once-20261017T000609Z/originals/raw/responses/5690-6313-debug_traceCall.json`。
- 副本：作者 ROOT `fixtures/t668-5690-6313-debug_traceCall.json`。
- 二者 SHA256：`ffb631773a9a98165f8520f321e947c56bb7a990cebcf212082478a1be47e2db`，均 26011B；frames=0，events=160，全部 diagnostic 原因包含 `Invalid regular expression (re2)` 与 `^0x[0-9a-f]{2440}$`。这只能证明旧模式失败，不能推断 storage 容量不足。

测试证据经逐 SHA 核验；未以 V8 编译旧模式冒充 RE2。Go 实测为现有 go1.25.4 darwin/arm64 标准库 regexp。抽跑恰好两项：

- `go run` 作者原 `re2_hex_compat_check.go`：rc=0，stderr 空。stdout 为 `old pattern rejected: error parsing regexp: invalid repeat count: {2440}`，并报告 fixed explicit-length checks passed: 26。覆盖三种大长度、短、奇数长一 nibble、非法 hex、前缀、非 ASCII、大小写与四种小长度。
- `python -B -m unittest -v test_remaining5.TestTracer.test_T669_real_re2_failure_fixture_and_hex_boundaries`：作者 ROOT 为 cwd，rc=0，原始 stderr 为 1 test / OK。该测试实际加载根 tracer 执行 27 个断言项，含短长一字节、非法字符、大小写归一化，以及 1536B OBSERVED / 1537B UNKNOWN_TRUNCATED；其 Node socket/HTTP 入口被阻断。

抽跑强制 GOTOOLCHAIN=local、GOPROXY=off、GOSUMDB=off，GOCACHE/GOMODCACHE/GOPATH/TMPDIR 全在本任务外置 TMP；另设 GOTELEMETRY=off、GOENV=off、PYTHONDONTWRITEBYTECODE=1，unset T653_FIXTURE_ROOT。无依赖安装或下载。精确 argv/cwd/env 见 `rerun-commands.json`，原始 stdout/stderr/rc 为 `rerun-go-re2.*`、`rerun-targeted-hex.*`。

作者六组正式测试记录的 stdout/stderr SHA 与 rc=0 全部和 MANIFEST 对上，包括 API shim 与 real61；本审未重跑它们。作者全部 33 份相关原始测试输出（包括失败记录和底层 Node 记录）已逐字节复制至 `author-raw/`，索引见 `author-raw-index.json`。作者完整原日志逐字节副本为 `author-component.log`；原始命令及 component.log 起止行号见 `author-commands.json`。

测试源码与 fixture 没有隐藏：根 `test_remaining5.py` 新增专项方法、T668 JSON fixture、唯一额外 Go 测试 helper 均在源索引与完整 SHA 清单中；`inputs/bootstrap_first_init.py.txt` 是复制保留的既有 fixture，本审未执行。审查计算与调用逻辑为本 OUT `audit_t670.py`；没有另写替代 tracer/reader。首次审查 helper 在导入 ssl 前替换 socket 类，造成 import TypeError、rc=1，原版本与原始失败输出保留为 `audit-initial-import-order.*`；预载 http.client 后改正本审 helper，最终 rc=0，50 项检查全通过。作者文件未动。

五份新 body 均逐字节对上真实 reader.load_plan() 输出；下表专指根 `derived-requests/`，不是旧 INDEX 或历史 actual-requests。

| 新 body | 字节 | SHA256 |
| --- | ---: | --- |
| 6310-eth_chainId.json | 62 | `197334bb730b128b1b049b81da3acb6873c8100117023003db8da7c4ae5e7d2a` |
| 6311-eth_getBlockByNumber.json | 85 | `b8f185de1a6454ff004cdaf3a4fb433ec78a461a7c81403a05aaa2dcf122bf6f` |
| 6312-eth_syncing.json | 62 | `1fa83c7aa770765d51cf39f2b76737030c5ab4145cda6727e7b3f912db3bf937` |
| 6313-debug_traceCall.json | 20699 | `27a6c252c576875519092334edf926c6480b1e69c9b06866d4ad6a11d8402abb` |
| 6314-eth_getBlockByNumber.json | 88 | `c7580e3549f10f654060c20f280853edef1e8ed984a88fccf8911ab08f91ab45` |

四个非 trace body 与旧 requests 及 actual-requests 逐字节一致。T668 历史 6313 原件 SHA `fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10`、20707B；独立执行“只替换 JSON 编码的内嵌 tracer”后与新 20699B body 完全相同。不是仅比较 tx 字典。

- 交易对象原字节 2569B，来自原 inputs、T668 原件与新请求三方完全一致；SHA256 `b1a4173b44bee979627a3b9913daca0016cda13bec95c35ac9c07ba98258315f`。
- calldata 为 1220B，解码原字节 SHA256 `670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9`；minProfit 解码为 36598387595494。`670c96f4…` 指该 SHA，calldata selector 为 `0xac832dd5`。
- N=90211074，blockHash=`0x1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895`，from=`0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a`，to=`0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe`，value=`0x0`，timeout=`5s`。params 恰三项，配置只含 tracer 与 timeout，无 override。

根 APPROVAL-CONTRACT-UNAPPROVED.json 的 contract 与真实 reader.approval_contract(plan) 完全相同，canonical 2987B，SHA256 `cf4ec21011833487824b63472e0d3b774535c36aa665d0925e1a1cc8bfce1c08`；文件 SHA256 `d168fbb52352998b9cd28de8bf85a2a2c16b0b5a97224b594c04e5641dccea2c`。approved 严格 false，issuer 为 T1_PENDING。旧 REQUEST-INDEX SHA `0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2` 保留，旧 trace body 为 18938B / `c87565616029c7816f83d1cc9a776d06953075ee21624c988438b0d9bb879e02`；新清单绑定在根 MANIFEST/新 contract/本 review 中。

范围排除须保留：作者根 `package/README-PACKAGE.txt:1` 明确写 T655 历史包。其 `package/token_storage_tracer.js:21` 仍为旧动态 `{bytes*2}` 模式，SHA `6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f`；package ACTUAL-REQUESTS 和根 actual-requests 也仍指历史 20707B trace。它们不是本次新组件，不能据本 ACCEPT 声称旧 package 已修复。根 REPORT/MANIFEST 指定的新源与 derived-requests 已明确，故此历史副本不否定根组件结论。

实际 carry 原件 SHA `c32755023d701b14c07a53ee0275d20c9b7205ebf7963e7fbac1e0c82f88143f`，63 行、31 attempts、logical=6313/raw_seq=5690/payload_bytes=3903488，剩余 1 次未分配。reader 第 322–327 行仍锁 55 行/27 attempts 的旧起点；本审只读调用 require_frozen_start(实际原件)，确实返回 `fresh_frozen27_carry_sha_required_no_resume`。未把离线 body 可派生误报为执行可达，未复用旧许可 3dd76653，未要求补丁同时修改实际 carry/重试路径。

实际 Nitro VM 的后续接口、事件容量、完整 slot/storage 覆盖仍未知；现有离线通过不足以证明这些性质。本次不添加额外虚构 gate，也不扩围作者代码。未运行 collector --run、SSH、RPC、远程、资金或 key 操作，未生成 approved=true。

源冻结证据：作者 evidence 全目录审查前后文件集合、大小与 SHA 完全相同，见 `source-freeze-before.json` 与 `source-freeze-after.json`。所有审阅原件的绝对路径、大小和完整 SHA 在 `originals-index.json`（113 项），审查产物及引用原件总清单在 `SHA256SUMS.txt`。工作树 HEAD 为 `7e9c5d1193b0fe4934ebbb176e4393bd95601a48`；现有修改见 `git-status.stdout`，本审未修改、清理或提交工作树。机器可读结论及逐项证据见 `review.json` / `audit-results.json`。
