[BLOCKED] T685 固定 stage / Linux import 自核

## 结论

未执行固定 stage，也未执行 Linux import。只做了两次固定 Ohio 目标的只读自核。远端 `/home/ubuntu/ohio_research` 为 uid 1000 的真实目录、非 symlink，但 mode 实测 `0775`，组可写；违反 T1K 补充要求“无组/他写权限”。base 与 stage 均不存在。按停机条款留证，不改权限、不建目录、不重试 stage/import。该结果不是资金终审，仍为 `NOT_FUNDS_ACCEPT`；PERF/main 未运行。

## 原件与离线核验

ART commit `e24a222192c9397386ef9ad4446a40de9122824a` 中的技术记录与工作树原字节一致，SHA256 `4f304e21f9e50e73af8655bf5db7a3f3af164dcdd5f25ab1448dcc6b5bc12ab7`，与派单所给 SHA 相同。绑定文件 SHA `f3c7c1e14c7bf61882b1638db00907fc456f5991bd2fe991817a69c6ea33211b`。两份 stdin 完整 framing 与 SHA 均通过本地复核：

- stage stdin：291875 bytes，SHA256 `8055cf5435884b399587e139c06bd3230e6d0c7b495f6a88840cdf623fe0faed`；4-byte 长度帧声明 receiver 11356 bytes，receiver SHA `0f5cc64d00ecd4f4eb25a9369a6b7410290872500805178c963c2e9d919f9d13`；其后 tar 280515 bytes，SHA `5df70b637fc3e6fe83dd87af6dcb1a6579fb084ae18fcae027013ebf6bff2dbf`。
- import stdin：5528 bytes，SHA256 `c21c8a3e1bff220bd10dba9b9c904e3343d9d741b37fc32abf706d7171cd7d4a`；4-byte 帧声明 helper 5524 bytes，helper SHA `c1b542dce97ed9ed42a4436e8a4f39c0f9ccd6b132e8d866cc1b028964dc0c50`，尾随字节 0。
- 本地从原 stage 帧提取并核 tar 46 个普通文件的字节数/SHA，逐项匹配冻结 receiver 的 `MEMBERS` allowlist；结果见 [46 成员核验](t685-stage-import-execution-20261017T0111Z/verified-46-member-check.json)。包、stdin 原件均未改。

## Ohio 只读自核

原始 argv、stdout、stderr、rc 分文件保存于 [自核证据目录](t685-stage-import-execution-20261017T0111Z/)。第一次远端只读 preflight rc=0、stderr 为空；解释器为 `/home/ubuntu/probe_venv/bin/python3`，版本 3.14.4、架构 aarch64；`eth-utils` 元数据版本 6.0.0、`pycryptodome` 3.23.0；固定 base/stage/run-out 均不存在。第二次即时 lstat rc=0、stderr 为空：euid=1000；父链无 symlink，`/home/ubuntu/ohio_research` dev=66305、ino=305778、uid=1000、gid=1000、mode=0775。其组写位违反补充硬条件，故停止。

技术记录只固定解释器路径，没有钉版本号 3.12.3。我的首个本地判定脚本曾自行加入该版本相等条件并返回 3；这是未由冻结原件支持的本地附加假设，已如实登记，不作为本次正式拦截依据。正式硬阻断是远端父目录 mode 0775，即使忽略该附加比较也必须停。

## 固定命令状态

原计划固定 stage/import argv 和 stdin SHA 保存在 `t685-stage-import-execution-20261017T0111Z/fixed-commands.json`。两项均未启动：

| 步骤 | rc | stdout / stderr |
|---|---:|---|
| 只读 preflight | 0 | 原件 `preflight.stdout` / `preflight.stderr` |
| 即时父链 lstat | 0 | 原件 `parent-lstat.stdout` / `parent-lstat.stderr` |
| 固定 stage | NOT RUN | 未产生，未向远端写入 |
| 固定 Linux import | NOT RUN | 未产生，未执行 bundle import |

没有读真实 key、接触生产账本/钱包锁、发起 RPC、初始化 genesis、安装依赖、运行 PERF/main 或启停服务。此停点不授权修权限或后续重试；需另行处置 parent 权限后再依指令审定。
