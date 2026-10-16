# G2 阶段C 最终ARM包与ABI窄修定向非作者审查报告

仅一条已验证路线，不代表可营利/快线打通。

## 1. 裁定汇总与状态分离
- SOURCE_SHADOW_SAFETY: PASS（源码硬线违规 0 处，白名单/拒密钥/账本锁均生效）
- LOOPBACK_EVIDENCE: PASS_LOOPBACK_ONLY（660s回放 5179 事件，提交/广播均为 0）
- ABI_NARROW_PATCH_AUDIT: PASS（原语单行 c_char 修改通过，单测 62/62，消除原 PENDING）
- WRAPPER_SCRIPT_SECURITY: PASS（移除 pgrep/cmdline 宽扫描，安全字段与 ss 不带 -p 生效，消除原阻断项）
- PACKAGE_PRELAUNCH_READY: READY_FOR_TIER1_PRECHECK（ARM aarch64 静态包校验 100% 通过，可提交一级审预检）
- TARGET_EXECUTED: UNKNOWN（目标实盘机未曾启动该二进制，真实性能与时延保持 UNKNOWN）
- PRODUCTION_CLEARED: NOT_CLEARED（本工单为非作者定向审查，禁止实盘放行/启动）

## 2. 交付清单、文件数与 SHA256SUMS 全校验
- 候选 AMD 根 MANIFEST：SHA `44d48ff5...`，条目数 1560 项（较 T303 基准 1465 项增量 95 项）。
- 唯一部署包：`deliver/g2-live-shadow-pkg-aarch64-20261016T001000Z`（旧 2355Z 包作废）。
- 包内 SHA256SUMS 文件 SHA `6cd005f3...`，`sha256sum -c` 校验 7 项通过（差值 0）：
  - `bin/g2-live-shadow`: `b2916fca...`（ELF 64-bit ARM aarch64 静态无解释器，差值 0）
  - `bin/start-live-shadow.sh`: `8f060ce1...`（差值 0）
  - `bin/stop-live-shadow.sh`: `70c53c85...`（差值 0）
  - `config/live-shadow.conf.example`: `f9829f39...`（差值 0）
  - `config/v2_fee_table.toml`: `5595032f...`（差值 0）
  - `DEPLOY-CHECKLIST.md`: `ed054b24...`（差值 0）
  - `AARCH64-BUILD-ONLY-primitive-c_char.patch`: `3091f5e3...`（差值 0）

## 3. ABI 原语窄修与两侧 181 源码一致性
- 原语变更：`src/g2_stage_a_runtime.rs:354` 仅单行 `statfs` 声明参数由 `*const i8` 改为 `*const std::ffi::c_char`。
- 源码哈希：由备份 `out/...-4318178e`（`4318178e...`）变为 `6562f431...`（修改 1 行，其余逻辑改动 0 处）。
- 两侧源码一致性：AMD 与 Mac 两侧 181 个源文件 SHA256 逐项比对，一致项 181/181（差值 0）。
- 工具链差异风险：Mac aarch64（rustc 1.93.0 / musl / panic=abort）与 AMD x86（rustc 1.98.1 / glibc / panic=unwind），重建 x86 二进制 `c8e1acec...`，残余风险已记录，不冒充跨架构已执行。

## 4. 封装脚本与检查表安全审计
- 禁令扫描：删除/覆写/自动清理指令 0 处，`pgrep -af` 0 处，`/proc/$PID/cmdline` 0 处，`ss -p` 0 处。
- 安全字段查询：对已知 PID 仅调用 `ps -o pid=` 与 `ps -o comm=`，无参数与环境变量泄露。
- 关键控制分支：`run.lock` 单实例 flock 互斥；二进制退出码 4（PERMANENT_STOP）写入持久 `PERMANENT_STOP.flag`；再次启动遇 flag 返回 6 拒启；无自动重启循环；`stop-live-shadow.sh` 仅识别 comm 并发送 STOP 文件。
- 资源口径统一：aarch64 / 1200MB / nice 10；可用内存 ≥2GiB 与磁盘 ≥5GiB 为人工建议，不设硬闸；R4 PID 1665321 仅核验不杀且不占 9642。

## 5. 同步重测原件核验与回环实测
- 单测原件：`TEST-STAGEA-after-cchar.txt` 14/14 通过；`TEST-LIVE-after-cchar.txt` 13/13 通过；全集 `TEST-LIVE-unit.txt` 62/62 通过。
- 60s 冒烟（`w/smoke-cchar`）：460 事件，would-send(dirty_hit) 2，control 0，提交 0，广播 0，strace 非回环 0。
- 边界用例：t8（缺目录 rc=2、错权限 rc=2、重复实例 rc=3、stop rc=0）；t9（403 触发 rc=4 写 flag，再启 rc=6，中继连接增加 0）；t10（已知 PID 活触发 rc=4 拒启且仅展示 comm=sleep）。
- CLI 验证：`env -i` 下执行 `--help` 返回码 0，打印 usage，套接字与密钥读取数均为 0，可作为实盘机首次 ABI 试跑。

## 6. 判据退化声明与不可折算指标
- 判据退化（DEGENERATE）：
  - 合成空块 3673 个（耗时 ~0）标 DEGENERATE，排除出交易链总时延裁决；
  - ArbOS 账户刷新在回环中样本数 n=0 标 DEGENERATE，仅依赖单元测试；
  - 冒烟测试候选数 n=2 标 DEGENERATE，分位数不作为性能裁决依据。
- 无法折算指标：
  - 目标机执行性能与时延：无法折算，原因是 未在实盘 ARM 机启动执行；
  - 真实中继网络时延：无法折算，原因是 缺乏中继端单调发送时间戳；
  - 日均 would-send 与净利润：无法折算，原因是 仅有 46 个固定 fixture 且 gas 为 100,000 固定假设。
