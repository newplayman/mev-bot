[DONE] T685 固定 stage + Linux import（仅技术动作）

## 结果

按本轮 T1K 补充对同一固定目标即时复核后，依 T685 原 SHA/argv 各执行一次 stage 与 Linux import，中间完成 46 成员远端校验。成功状态为 `PASS_STAGE_46_IMPORT_ONLY_NOT_PERF_NOT_C4`。此前的 `REPORT-T685-STAGE-IMPORT.md` 和失败自核原件保留；此次补充按其授权解释组写位：远端 ubuntu 组显式成员为空，主组成员 UID 仅 1000，因此 parent 的 0775 组写位只授予当前执行 UID；没有 chmod。

没有运行 PERF/main、读取真实 key、触碰账本/钱包锁、调用 RPC、初始化 genesis、安装依赖或启停服务。本结果不是资金接受或 PERF/C4 通过。

## 冻结输入核对

技术记录原件与 ART commit `e24a222192c9397386ef9ad4446a40de9122824a` 同字节，SHA256 `4f304e21f9e50e73af8655bf5db7a3f3af164dcdd5f25ab1448dcc6b5bc12ab7`；execution bindings SHA `f3c7c1e14c7bf61882b1638db00907fc456f5991bd2fe991817a69c6ea33211b`。stage/import 的完整 stdin SHA 分别为 `8055cf5435884b399587e139c06bd3230e6d0c7b495f6a88840cdf623fe0faed`（291875 bytes）和 `c21c8a3e1bff220bd10dba9b9c904e3343d9d741b37fc32abf706d7171cd7d4a`（5528 bytes）。包 SHA `5df70b637fc3e6fe83dd87af6dcb1a6579fb084ae18fcae027013ebf6bff2dbf`、receiver SHA `0f5cc64d00ecd4f4eb25a9369a6b7410290872500805178c963c2e9d919f9d13`、importer SHA `c1b542dce97ed9ed42a4436e8a4f39c0f9ccd6b132e8d866cc1b028964dc0c50` 均匹配冻结记录。46 个成员在本地逐项匹配 receiver allowlist，远端安装后再次逐项核对路径集合、字节数、SHA、普通文件类型、uid 1000 和 mode 0600，全部通过。

## 即时远端自核

preflight/lstat 原始记录在 `ops/t2/liq/t685-stage-import-execution-r2-20261017T011549Z/`。执行用户 euid=1000；`ubuntu` gid=1000、显式成员 `[]`、主组成员 UID `[1000]`。父链均为真实目录且无 symlink；固定 parent `/home/ubuntu/ohio_research` 的 dev/ino `66305/305778`、uid/gid `1000/1000`、mode `0775`，无 other-write。base/stage/run-out 运行前均不存在。解释器路径 `/home/ubuntu/probe_venv/bin/python3`，版本 CPython 3.14.4、Linux aarch64；`eth-utils` 6.0.0、`pycryptodome` 3.23.0 元数据可读。以上符合本轮补充裁定及 importer 固定 ABI。

## 执行原件

原始实际 argv、stdin SHA、cwd、起始时刻及 stdout/stderr/rc 均分别保存在同一证据目录：

| 阶段 | rc | stdout | stderr |
|---|---:|---|---|
| 即时 preflight | 0 | `preflight.stdout` | `preflight.stderr`（0 bytes） |
| 固定 stage（一次） | 0 | `RECEIVED_T677_PACKAGE /home/ubuntu/ohio_research/t677-cursor-perf-20261017T003438Z/stage 5df70b...` | `stage.stderr`（0 bytes） |
| 46 成员远端校验 | 0 | `PASS_46_MEMBERS_REMOTE_BYTES_SHA_MODE_UID`，46 项 | `member-check.stderr`（0 bytes） |
| 固定 Linux import-only（一次） | 0 | `IMPORT_ONLY_NOT_PERF_NOT_C4` | `import.stderr`（0 bytes） |

import 输出确认 ABI 3.14.4/aarch64、要求模块已加载、`eth_account` lazy signer 模块未加载、`network_attempts=0`、`harness_entrypoint_called=false`。命令和完整成员逐项 SHA 清单可查看 [执行证据目录](t685-stage-import-execution-r2-20261017T011549Z/)，最终状态见 `execution-status.json`。没有执行任何重试步骤。
