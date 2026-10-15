# T282 阶段B合流独立非作者high审报告

- 审查身份：独立非作者high审查员（agy2） | 时间：2026-10-15T21:58:00Z
- 原ROOT：d3-111-claude:/data2/liq-g2-stageb-20261015T211921Z（MANIFEST SHA: 5377539c637c763b7cb7a5aa543fcaf8df0005ad19074de24e485a47c875679c）
- 新ROOT：d3-111-claude:/data2/liq-stageb-independent-high-20261015T214157Z | 原ROOT前后SHA完全一致（0写入）
- 锁定Lock：8bb786b517160b43030ea28ff18503d933b0202cdba5f753c70d3abc6584a22b（第三方包新增0，delta=0）
- 原语SHA：rh_preexec/src/g2_stage_a_runtime.rs = 4318178eede9d83577fba0e12b5c1c15a291527609e4044b4f3d67a1e910c633（逐字未改）

## 1. 静态安全性与调用合规（ACCEPT）
- 违规调用扫描：tools/与patch中无rm/unlink/shutil.rmtree/os.remove/TempDir（仅Rust HashMap::remove 1处）；宽ps调用0次；无凭据泄露。
- 资金与密钥隔离：无真实密钥读取（仅测试合成密钥）；测试签名不落正文（g2_stage_a_runtime.rs:556断言落盘仅txhash）。

## 2. 重点A：路径独立发现与逐wei对齐（ACCEPT）
- 路径发现：不提供route_id（m4_g1_stageb.rs:460-490），从触及池状态独立发现V3->V2环路（枚举cycles=2，报价点108）。
- 逐wei对齐：42笔提交中，41笔与Stage A完全一致（差值0 wei，0 false）；1笔NOT_COMPARABLE为b88770401（无Stage A参考报价，3%未验证，不计盈利）。
- 存储槽对账：oracle slot（v3.slot0, v3.slot4, v2.slot8）匹配率3/3（100%）。生产脏池边界明确为阶段C范围。

## 3. 重点B：黄金分割与边界防护（ACCEPT）
- 黄金分割48次（quoter.rs:165-190）：精度截断阈值1_000_000 wei；800 µs预算下耗时p50=251.3 µs，p99=337.3 µs，max=337.3 µs（0超界，0截断）。
- word_boundary_steps（quoter.rs:27-115）：false时单tick窗口外报STATE_RANGE_INCOMPLETE；缺tick/bitmap报UNKNOWN；epoch/溢出/零金额均fail-closed。

## 4. 重点C：启动暂存隔离与M2分母核验（ACCEPT）
- 暂存机制：blockpack.rs:41-52 thread_local STAGE在STAGE_PREPARE=true时单次预备，运行中.remove(&tag)单次消费清空，无跨事件泄漏与时间穿梭。
- 离线边界：53个fixture为独立父态复位，不代表真实连续链增量正确。
- M2分母对账：总事件55，提交42（42不同块，17重块>=30tx），拒绝13（9类失败原因均fail-closed生效）。

## 5. 重点D & E：原语不变量、SIGKILL与独立重跑（ACCEPT）
- SIGKILL 4×3反例：4杀点×3轮共12次均rc=-9，重启恢复为UNKNOWN_REQUIRES_READONLY_RECONCILIATION或Intent，worker拒绝启动（Stopped），0重发。
- 网络隔离：STRACE-NET-B中AF_INET=2（仅127.0.0.1桩），AF_UNIX=47（budget.sock），非本地网络连接=0。
- 新ROOT离线重跑（nice 10, -j2, RSS≤4GiB）：Stage A单测28/28通过（0.01s）；rh_discovery测试16/16通过（1.47s）。

## 6. M3真实状态评估与利润核验（UNKNOWN）
- 评估分母53：仅3/53具备真实N-1状态，50/53因状态缺失判定UNKNOWN_STATE_MISSING（附50项补采清单k1_state_request_list.json）。
- 生产模式：3笔均因代币税未知判UNSUPPORTED（fail-closed）；诊断模式（假设税=0）3笔均找回触及池。
- 利润与差值：
  - 0x05219cfc：本地毛利 263,253,425,838,538 wei vs 赢家净收益 228,637,323,823,213 wei（差值 +34,616,102,015,325 wei）
  - 0x0fe27c39：本地毛利 17,381,296,289,503,085 wei vs 赢家净收益 6,991,829,443,455,980 wei（差值 +10,389,466,846,047,105 wei，本地为赢家2.486倍，未经验证不计盈利）
  - 0x2c6e130f：本地毛利 270,667,548,928,679 wei vs 赢家净收益 255,165,066,036,979 wei（差值 +15,502,482,891,700 wei）
- 判据明确：50项状态缺失不伪装通过；M3结论为UNKNOWN。

## 7. 裁决结论
- 阶段B合流代码与M1/M2离线指标：ACCEPT。
- M3全量53候选召回：UNKNOWN（受限生产税与N-1状态缺失）。
- 阶段C准入前置条件：补齐50项N-1池状态、代币转账税证据、V4无hook真实状态测试，以及连续块增量对账。
