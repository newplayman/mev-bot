[DONE] T657 COMPONENT_PENDING_REVIEW

# T657 T655 精确 stage helper 本地准备

只在新 OUT/TMPDIR 准备并验证本地接收器、fixture 与命令草案。T655 package tar 以原字节复制；三源、旧 INDEX、五旧请求、inputs、实际五请求、contract 以及已通过的 T655 preflight 均未改。未运行 SSH/SCP、RPC/HTTP、真实 `/data2` 写入、锁账、key/sign/send、approval 创建或 reader `--run`。远程 STAGING_ROOT/NEW_OUTPUT/approval 是否存在仍为 UNKNOWN。

## 包和接收器

- [原 tar 复制件](package.tar.gz)：62,310 bytes，SHA256 `225dae434056f3a1533f8218184b5ece97e257a78946e2dd9d87b3f1947e76d6`，与 T655 原件逐字节相同。实际包含 29 个 regular 成员，展开总长 244,389 bytes。 [RECEIVER-MANIFEST.json](RECEIVER-MANIFEST.json) 含 29 成员的路径、大小和 SHA allowlist。
- [receive_stdin.py](receive_stdin.py)：97,166 bytes，SHA256 `eb29bcc1214832e5f48a5532f233d1e9ce94460754f6a12050a2ab04693f0760`，小于 200 KB；脚本内嵌该 tar 的 base64 字节，不从 stdin 另收任意归档。固定目标 `/data2/liq-t640-prepared-20261016T225217Z`，拒绝 argv，不读 destination 环境变量。
- 先校验嵌入 tar 长度/SHA，再校验全部 29 个成员的 regular 类型、无 PAX、相对路径/allowlist/无重复、逐项长度/SHA 和总展开上限；完成后才打开 `/data2` 并创建目标。使用 `/data2` FD 的 `(st_dev, st_ino)` 与路径 identity 检查、`dir_fd` 固定父级；目标/嵌套目录 0700，文件以 `O_EXCL|O_NOFOLLOW` 创建并设为 0600。绝不 `extractall`。归档名固定保留 `package/` 前缀用于验证，写入时仅剥离此固定前缀，使 reader 落在 STAGING_ROOT 根部。
- 若目标已存在（目录、文件或链接），创建即失败；验证失败不创建目标。mkdir 后的失败保留部分文件，不重试、不清理、不覆盖、不续用。脚本只放包，不创建 output/carry/approval，也不碰 legacy 或服务；脚本本身不自行执行。
- [T628 方法对应说明](RECEIVER-METHOD-DIFF.md)：引用 T628 transport helper SHA `06ef7a1f72045c23f16ac108a14c172fc4239d9469f8e5218dfc6fcc8bfd8e27` 和 stage helper SHA `e6211c9a323aae7fe7b7bee3459f505b60cf9b46f923012232651735c7f621d3`。旧 helper 固定不同 archive/member set/destination；本交付用内嵌 payload 的一条固定 stdin receiver，不执行或改写旧 helper。

## fixture 验证

[local_fixture_tests.py](local_fixture_tests.py) 在 TMPDIR 的新临时父目录 FD 上调用内部 fixture seam；正式入口仍固定 `/data2`，没有任意路径 CLI。最终 12 项全部通过，RC 0：真实 29 成员完整写出与逐项 SHA/权限；归档 SHA 损坏、成员 payload/SHA 不符、重复名、绝对路径、`..` 路径和 symlink 成员拒收；预先存在的目录和 symlink 不覆盖；成功后第二次调用拒绝；外部 destination env 与 argv 不能改变目标。完整命令、测试名及 stdout/stderr/rc SHA 见 [LOCAL-FIXTURE-TESTS.json](LOCAL-FIXTURE-TESTS.json) 和 `tests/`。

最初一轮有一个 fixture 构造错误：重复名用例把成员名设成了它自身，未形成重复，导致该轮 RC 1。失败原件保存在 `tests/initial-attempt/`；修正 fixture 后后续轮次及最终 12 项均 RC 0，历史输出未覆盖。

独立 delivery verify RC 0，确认 tar 原 SHA/拷贝、embedded bytes、成员表、接收器 stdin SHA、contract 来源和未创建 approval。输出见 `verification/`。没有重跑 T655 的包 preflight、27 测试或 61 帧测试。

## 草案命令与边界

[EXACT-COMMANDS.json/txt](EXACT-COMMANDS.json) 标记 `DRAFT_NOT_APPROVED`，列有完整本地 SSH argv/ stdin bytes+SHA、未来远程默认 preflight/run 的 SSH argv、stdin、cwd、env。合并 transport+stage 的草案为：

`/usr/bin/ssh -T -o BatchMode=yes -o ConnectionAttempts=1 -o ConnectTimeout=10 d3-111-claude /usr/bin/env -u T653_FIXTURE_ROOT /usr/bin/python3 -B - < receive_stdin.py`

它只是未来提案，本轮没有执行。远程 preflight/run 均显式 unset `T653_FIXTURE_ROOT`；run 的唯一 SHA 占位为无效 token `T1_APPROVAL_SHA256_PENDING_NOT_A_SHA`，没有创建 `approved=true`。T655 contract SHA 仍为 `a2c4d29631a8ea9236ecd854247e8924f15e53006efd75bc9d655e789989ee13`，新 6313 body SHA 仍为 `fedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10`。

后续只在根级核过 T653、package、contract、receiver 和 argv 后，才单独讨论该 0RPC transport+stage 草案；路径若已存在立即停，不删除或复用。AMD default preflight 与之后 T1 外部签发、SHA 绑定和余 5 次执行审查属于后续独立步骤，不由本任务自动继续。

**组件状态：** `COMPONENT_PENDING_REVIEW`，未远程 stage，未授权执行。
