# G2 阶段C 实时WS客户端与影子源码非作者审查报告

仅一条已验证路线，不代表可营利/快线打通。

## 1. 审查结论与裁定
- SOURCE_SHADOW_SAFETY: PASS（架构无关源码安全；硬线违规 0 处，白名单/拒密钥/账本锁均生效）
- LOOPBACK_EVIDENCE: PASS_LOOPBACK_ONLY（660s回环 5179 事件，提交/广播均为 0）
- ARM_DEPLOY_READY: NOT_READY（aarch64 静态包未在目标机启动验证；封装脚本含宽命令扫描被阻断）
- PRODUCTION_CLEARED: NOT_CLEARED（本工单明确禁止实盘放行/启动）

## 2. 冻结入审清单与源码变更记录
- 冻结基准：MANIFEST a8c71e59...（1362文件）与 RESULT 0b9f2e46...。
- 基础源码固定：g2_live.rs（4def458b...）、g2_live_ws.rs（cd132ca4...）、lib.rs（95c807e2...）、Cargo.lock（e8dd414c...，+8条依赖边，第三方新包 0 个）。
- 变化记录：作者在 23:42Z 于 g2_live_shadow.rs 779-780 行补入 exit(4) 永久停机码（变更为 c10ed548...，+245字节），重新编译 x86 二进制为 34a541ee...；原审 895c76bb... 归入 superseded；MANIFEST 重跑更新为 75b55021...（1465文件）。均已独立记录。
- 一级批准追更：src/g2_stage_a_runtime.rs:354 仅一行 c_char ABI 修（源码变为 6562f431...，无签名/意图/令牌改动）；AMD 30min 同步重测待作者提交，先标 PENDING。

## 3. 核心安全属性与机制核验（实测数值）
- 硬线检查：Rust 源码未检出 rm/unlink/remove_file/remove_dir/replace 等删除覆盖 API（0 处）。
- 内存与看门狗：实测 RSS 7,336~12,924 kB（最大 12.62 MB），距 3,500 MB 上限余量 3,487.38 MB。
- 主机账本锁：并发数限制 1，滚动 1 小时 ≤6 次；实测初次退避 30.331s 与 30.333s（距 30.0s 偏差 +0.331s, +0.333s）；403 触发 PERMANENT_STOP，账本追加写 0 覆盖 0 游标删除。
- 端口与 RPC：仅允许回环及 172.31.20.134:9642/8547，RPC 限制 9 个只读方法，eth_send* 拒绝率 100%（单测与 T7 实测 11/11 拒绝）。
- 部署脚本阻断：aarch 包 start-live-shadow.sh:33-34 含有两次 pgrep -af 宽命令行扫描，违反 V006 安全字段规则，生产禁止直接执行该封装脚本（核心二进制独立）。
- 现场核实：一级确认 9642 当前 0 连接，R4 PID 1665321 不占 9642。旧交付文档 DEPLOY-CHECKLIST §0/§2 称 R4 占 9642 属文档误口径，不擅改服务。DEPLOY §2 要求 >4GiB 与 3.8GB 实盘机矛盾，属作者文档口径差，不增设资源门槛。

## 4. 状态拉取、REVM执行与搜索逻辑
- 缺失节点：严格通过 probe 收集后单批 JSON-RPC 补拉，不默认赋零；节点三项全零才计入 verified_empty_accounts（主回放 40,103 次）。
- ArbOS 账户：每块通过 refresh_cached_account 在 block-1 刷新已缓存槽；因无用户 tx 触及，刷新槽数恒 0，e2e 样本 n=0 标 DEGENERATE，仅依赖单测。
- CycleSearch 触发：整块所有 tx 执行且 REVM commit 后每 feed 消息搜 1 次，非逐 tx 搜索。
- 脏池分离：dirty_hit（真实写）28 次计入 would-send；cold_resync_expansion（重同步全搜）计入 control，主回放 0 次，合成 T5 产生 37 次 control 均被完全排除。
- 隔离区：88770401 及毛利率 >1% 写入 review-needed.jsonl，主回放 0 次。

## 5. 端到端回环与时延换算分析
- 660s 主回放（895c76bb...）：5179 事件，Extend 3674，Gap 1226，would-send 28，提交 0，广播 0，strace 外部调用 0。
- 判据退化声明：合成空块 3673 个（耗时 ~0）标 DEGENERATE，排除出交易链总判。
- 时延拆解（含队排与冷拉）：
  - Extend 含 tx（n=1094）：recv→end p50=9.44ms，p90=70.31ms，p99=193.67ms；排队 p50=0.12ms，p99=162.18ms。
  - 候选 28（含冷读）：recv→end p50=163.44ms，p90=174.53ms，p99=181.49ms；冷读 p50=154.71ms；热路径（扣冷读）p50=8.65ms（单列，不代表全链路）。
- 无法折算指标：
  - 上游至本地网络时延：无法折算，原因是 L2 头为秒级出块时间戳，非入队单调戳且跨时钟域。
  - 实盘节点批量 RTT：无法折算，原因是 仅有本地 mock 回环数据，未连实盘节点。
  - 每天 would-send 数与真实利润：无法折算，原因是 46 个 fixture 重放产物，gas 为 100,000 固定假设未精确模拟。
