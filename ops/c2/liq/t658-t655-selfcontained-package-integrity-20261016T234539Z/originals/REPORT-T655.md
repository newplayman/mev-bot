[DONE] T655 COMPONENT_PENDING_REVIEW

# T655 自包含分发包准备

仅完成本机只读输入检查、package 生成和离线验证。三源原字节未改；没有独审结论，不代表独审通过。未执行 SSH/SCP、RPC/HTTP、stage、collector `--run`，未创建批准文件或 `approved=true`。远程 STAGING_ROOT/NEW_OUTPUT 是否已存在未知。

## 交件

- 包：`package.tar.gz`，SHA256 `225dae434056f3a1533f8218184b5ece97e257a78946e2dd9d87b3f1947e76d6`，62,310 bytes。
- `package/PACKAGE-MANIFEST.json` 列出除其自身外每个成员的相对路径、regular 类型、bytes、SHA；共 28 项。tar 内总计 29 个 regular 成员，包含 manifest。外层 `TOTAL-MANIFEST.json` 记录包成员、压缩包、命令草案、报告及 preflight 原件 SHA。
- `package/SOURCE-MAP.json` 逐成员列出 T653/T640 来源路径与原 SHA；T640 的 11 个 `inputs/` 文件、原五请求、原 INDEX 均原字节带入。没有复制测试运行产物/cache。
- 三个 T653 源字节逐一匹配冻结值：tracer `6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f`；reader `1d8b05be4fb1f71f637808c062b8d49ab30d3354d7e48b8346796643513809ee`；test `003accdbfc34ff965a39dd9ab7872059e8686254c9628246ea0df7780d3b17d8`。控制器 `BASELINE-SOURCE-SNAPSHOT.json` 里的旧 SHA 与用户给定值吻合。
- 原 `REQUEST-INDEX.json` SHA 保持 `0aea1a2dffc279716312d82670de7dca649da30c58f49e312aa49d1b63e685e2`；原 6313 body 保留于 `requests/6313-debug_traceCall.json`，SHA `c87565616029c7816f83d1cc9a776d06953075ee21624c988438b0d9bb879e02`。INDEX 仅供旧请求绑定校验，不表示正式发送 body SHA。
- 本机独立 `/usr/bin/python3 -B` 进程从 package 根调用真实 `reader.load_plan()`/`expected_requests()` 派生五条，写入 `actual-requests/` 与 `ACTUAL-REQUESTS.json`。新 6313 是 SHA `fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10`、20,707 bytes；其余四条分别与旧 body SHA/字节完全相同。正式 reader 仍从 `load_plan()` 派生并发送，不读取审计副本来覆盖旧 INDEX。
- 原 6313 内层 tx 2569 bytes，字节来自原请求；calldata SHA `670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9`；N/N hash、5s timeout、原参数/minProfit 保持。合约由本包 reader 对派生 plan 实算：`package/APPROVAL-CONTRACT-UNAPPROVED.json`，contract SHA `a2c4d29631a8ea9236ecd854247e8924f15e53006efd75bc9d655e789989ee13`；状态为 `UNAPPROVED`，`approved:false`，无 T1 文件 SHA 或伪造许可。

## 自包含离线 preflight

从 tar 解包到仅位于指定 TMPDIR 的新目录后，在解包根执行：

`env -u T653_FIXTURE_ROOT T655_SOCKET_GUARD_LOG=<OUT>/evidence/local-preflight/socket-guard.json PYTHONPATH=<TMPDIR>/socket-guard /usr/bin/python3 -B <TMPDIR>/preflight-unpack/package/remaining5_reader.py --preflight`

实际 argv/cwd/环境保存在 `local-preflight/command.actual.json`，路径与 fixture 环境证据及完整 stdout/stderr/rc 保存在 `local-preflight/`；派生子进程 argv（含 `-c` 内容）、cwd 和结果路径见 `DERIVATION-ARGV.json`。RC `0`；输出 `PREPARED_OFFLINE_ONLY_APPROVAL_REQUIRED`、`network_used:false`、`request_count:5`，carry 为 55 rows/27 attempts，计数 logical 6309、raw_seq 5686、payload_bytes 3854582，diagnostic end 32。socket guard 确认已加载，connect/connect_ex/create_connection/create_server 均 0 次，实际网络调用 0。它只证明本机包完整性和默认离线分支，不是 AMD 实机预检或 production ready。没有重跑 27 测试或 61 帧测试；T653 已有测试/失败记录保留在其原 ROOT 未改动。

## 命令草案与后续闸门

`EXACT-COMMANDS.json/txt` 均为 `DRAFT_NOT_APPROVED`。固定路径不变：STAGING_ROOT `/data2/liq-t640-prepared-20261016T225217Z`，APPROVAL_PATH `/data2/liq-research-scope/approvals/T640-execution-approval.json`，输出 `/data2/liq-t640-source143-custom-trace-20261016T225217Z`，共享 carry/lock 不变。正式 preflight/run 均显式 `env -u T653_FIXTURE_ROOT`，不含 Mac fixture 路径。

T628 的 transport receiver/helper SHA 固定于 T622 archive/destination/member set，不能直接复用；其 stage helper `e6211c9a323aae7fe7b7bee3459f505b60cf9b46f923012232651735c7f621d3` 也绑定旧 allowlist/destination。草案记录 transport stdin 包 SHA、SSH 候选前缀和最小适配审查项；没有发明或执行新的远程接收器。真正可执行的 0RPC transport/stage argv 需根级下一轮单独审核。未来 stage 必须先验证 archive 与每个 regular 成员 SHA，再在新目录拒覆盖创建 0700 目录及 O_EXCL/NOFOLLOW 0600 文件。

后续顺序：根级独审通过并核包/argv → 根级单独审 0RPC transport/stage → 后续重新绑定本包实际 contract 与 T1 外部签发的批准文件完整 SHA，另审余 5 次执行。未来 approval 创建不属于本轮；当前 SHA 占位 `T1_APPROVAL_SHA256_PENDING_NOT_A_SHA` 明确不是有效 SHA。无自动续跑或已有许可。

**待根级审查：** T653 三源、精确包/argv；transport/stage helper 适配。**组件状态：** `COMPONENT_PENDING_REVIEW`。
