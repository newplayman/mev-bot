# 历史 v4（已作废；请勿粘贴或执行）

【用户授权 C020 batch1 执行版 v4（执行日 2026-10-13 UTC）】我同意并授权本轮按 C037-R2 只读演练通过的版本执行：controller ff044a63a68793b2、runner e194f6471193a86e、transport 2d8a3f4d187cc786、funds_path d85b8ccfd25aa1ab、runpack 4085c721fdabbed7、reconcile CLI da827ee478876a57、C028 生成器 7ebb346b7856f2e2、manifest 4d5032b7b516c0f3、live controller config /home/ubuntu/ohio_research/c020-t033-20261013T0427Z/c020-live-controller-config.json（SHA 444c6819fd9f78dd，feed_lock_path=/home/ubuntu/ohio_research/liq-feed.lock、wallet_lock_path=/home/ubuntu/ohio_research/probe-wallet.lock）、fund config c51bc11dfaa43246、live 共享账本 /home/ubuntu/ohio_research/c020-t027-20261012T1948Z/output/budget-ledger.json（SHA 02bdfef04b55f3a8，through_utc=2026-10-13T00:00:00Z）。步骤：①确认上述 SHA、两条锁路径、账本 through_utc 等于当天 UTC 零点、两端 pending=latest=257，任一不符即停；②在 T-025/C037-R2 同一 workspace、同一长录制 venv 与环境变量下，用该 live config 原地 --rehearse，全部闸（含 live 账本直验闸）PASS 且逐笔路由 20/20 为 rh_official 才继续；③停掉现有外部长录制（root-launch 进程组），立即用同一 live config 激活 C020 控制器，由控制器接管 feed 与录制并跑 batch1：20 笔仅走 rh_official、0 ms、探针 EOA 零值自转账、日 gas ≤$1、10/16 前累计 ≤$3（含已花 $0.0639）、单窗 1800 s、任何 UNKNOWN 即停、不跑第二批；④若激活失败或控制器退出、录制停写，按 feedguard 退避后用原方式重起长录制并确认写入；⑤报告成功笔数、每笔实际路由、gas 花费、有无 UNKNOWN、录制状态。全程任何不符即停，不得自行放宽。


## v5 执行历史（15:33Z 已执行且被拒，单次授权已用；不可复制重执行）

v5 本次官方拒绝 intrinsic gas too low；C039→v6已按一级17:40/17:55裁决终止，改PROBE-LITE信封式授权准备。下列旧原文仅作审计记录，不作为待执行草稿。

本文件和一级转发不是用户授权；只有用户本人在 t2-liq/c112 当轮贴出以下原文才授权执行。旧 v4、9c76659f manifest 与 a11b7d43 config 均不适用于本版。

> 【用户授权 C020 batch1 执行版 v5】我授权本轮仅以冻结 manifest SHA 75893841209cb44d3a86ca69fdb8235fc1cac9141ac6a3885780982a9687d04c 及其 candidate_sha256 全部 39 个文件（完整 SHA 清单附后）执行；c020_controller.py SHA 8c1b9a2d660cf04366a4388272b2f2e58548207da72de97c439057e115bb8da4；r028_trigger_runner.py SHA 139819a9a609f6d9771d31fc968e53f18f53984948a22905daff4556df5a7b76；r011_send_prepare.py SHA 06b158e6986b79601a137a1cf93366fb166b983bbfbda27432cfff5dd0974f22；r028_funds_path.py SHA d85b8ccfd25aa1ab82c0e0e1ac3de071aa5175299ed87262eac446147a3a4f20；r046_runpack.py SHA 31cf6294ff13b8192b47dc4381472a5281051b89fe39f3273f95bf838998e6ef；reconcile_not_onchain.py SHA da827ee478876a57ba255002ec14fa485fe0058bc996def214a54e07f60eeba9；make_c020_batch1_config.py SHA 90f8f66c2fa22903ca2d1f204f757c8b9d51e61417ef09ce1f69daac89d650f7；build_readonly_settlement_closure.py SHA c953012603222cb73ee4bdb381b04ca5c4925c56e1043528bddbca477b66b1da；R040 二进制 SHA 4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25；live controller config /home/ubuntu/ohio_research/c020-c038l-20261013T0930Z/output/pathfix-20261013T124330Z/c020-live-controller-config.json、SHA 05ca8b4a6c44901abed088f60e106a2c1c996c08dc4483ee71e621b0dd10a8af；fund config /home/ubuntu/ohio_research/c020-c038l-20261013T0930Z/output/fund-static-config.json、SHA cfbc91ded6a3d32f888d3040833ead54f794e523ed50926ac5745bc445e7d666，workspace=/home/ubuntu/ohio_research/c020-c038l-20261013T0930Z/workspace，沿用已演练的长录制 venv。生产 feed_lock_path=/home/ubuntu/ohio_research/liq-feed.lock、wallet_lock_path=/home/ubuntu/ohio_research/probe-wallet.lock、PROBE_STOP=/home/ubuntu/ohio_research/control/PROBE_STOP，配置路径必须逐字一致；新旧哨兵任一存在或检查 UNKNOWN 即停，只引用凭据文件而不打印/复制内容、不移除任何 STOP。授权窗口自本人贴出起至 2026-10-16T23:59:00Z，仅 batch1 一次、20 笔仅 rh_official、0 ms、单窗 1800 s、chainId=4663，唯一探针 EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A 的零值 EOA 自转账，不运行第二批。全部 RH 探针共享日 gas ≤$1、至窗口结束累计 ≤$3，包含既有累计 $0.0639456652042383010 及后续共享 journal 支出。授权钉账本重建程序 r046_runpack.py 上述 SHA 与输入来源（候选 inputs/budget-carry.jsonl、同源只读 canonical receipt/block closure、inputs/validation-journal.jsonl、共享 journal /home/ubuntu/ohio_research/c006-timed-autofire/timed-journal.jsonl）；每次 prepare 自动重建共享预算账本到当天 UTC 00:00、验证来源/覆盖/无重复/合计/未决 nonce，并保存动态 ledger SHA；不钉会跨日过期的账本内容 SHA、不重新授权跨日。报价激活及发送前现取并校验 Coinbase ETH/USD：固定 $2384.22925–$2635.20075、年龄 ≤300 s，超区间、过期或读取 UNKNOWN 即停止，不自动扩区间或改配置。先完成下列 t2 自检，任何不满足都不激活；核对 SHA 后以同一 config 原地只读预飞，各闸 PASS、20/20 路由等于 rh_official。只有全部通过后才授权按已验接管流程停止原外部长录制、立即以同一配置 --activate，由 controller 独占 feed/wallet flock 并接管同源录制；锁获取失败即停止，feedguard 并发=1、退避与滚动预算不绕过。签名之前再次核余额足够批预算与 gas 保留、pending=latest、未决 nonce=0；保持 gas_limit=21000、gas_hard_limit=60000、max_fee_gwei≤0.05、max_priority_fee_gwei≤0.001。提交被拒、429/403、超时、UNKNOWN、余额/nonce/预算/报价/录制/锁异常或停止哨兵出现，立即停止新增签名和发送；不回退其他路由、不重发、不推进下一 nonce、不轮换 IP，不掩盖未决 nonce。只做有界只读结算核验；本金损失 $0，可能已落链的 gas 仍计入预算。若接管失败/退出或录制停写，仅按已授权原录制恢复流程与 feedguard 退避恢复并确认写入，不人工绕过连接闸。结束或停止后 15 min 内报告触发/发送/结算数、每笔实际路由/tx hash/gas、pending/latest 与共享 journal/余额/账本对账，证明 0 未决 nonce；不能证明则保留 UNKNOWN 并停止，不宣称清零；同时确认录制继续写入并按候选设定保持至少 24 h。任何 SHA 漂移或范围变化均需重新审核和本人授权，不自行放宽。

### 激活前 t2 自检清单

- 确认授权为用户本人本轮原话；一级转发、草稿、三级报告和演练结果均不能代替；当前时间未超过 2026-10-16T23:59:00Z。
- 本地与部署 workspace 全 39 文件、manifest、config、fund config、R040 SHA 与本节全部匹配；config bytes 未变、三条生产路径逐字一致，`_rehearse` 不得为 true。任何漂移停止。
- 现有真实 feed 连续在线 ≥3 min，原录制持续写入；feedguard 滚动小时使用 ≤4/6、余量 ≥2，活动 lease=1、无 ban/Cloudflare challenge/4xx；证据 UNKNOWN 即停，不手动起停 feed/录制。演练 loopback 的进程数不可混作真实连接数。
- 生产锁仅只读检查存在/owner/holder：feed holder 是当前 recorder/runtime，wallet 不被其他作业持有；新 PROBE_STOP 直验、live 新旧哨兵并集检查，仅检查存在性而不读 secrets 内容。激活后仍须成功独占 wallet flock，失败即 fail-closed。
- 当轮动态报价在固定区间且 ≤300 s；chainId=4663、canonical/rh_official nonce 一致且 pending=latest（257 仅历史快照，不钉过期值）；rh_official 只读余额 ≥当轮预算折算+gas reserve，缺证据不加载 key。
- 重建程序与只读 closure builder SHA 不变；prepare 账本 through 为当天 UTC 午夜，carry/closure/validation/shared journal 来源与覆盖校验通过、无重复和未决 nonce，今日≤$1、累计≤$3。账本内容 SHA 只记证据，不作为跨日授权钉。
- 单批 20/20 `rh_official`、0 ms、1800 s，先同 SHA 只读预飞全闸 PASS；提交至多一次，无 fallback/UNKNOWN 重试/下一 nonce。dRPC 每 transport ≤1/s、60/min、1800/30min、timeout≤2 s、429/403 停止；同 IP 其他调用量 UNKNOWN，不将此当全 IP 限速证明，不增并发或换 IP。
- 全部满足后才使用本人授权的接管步骤；失败仍留停止闸和 nonce 现场，恢复录制遵循既有 feedguard。批后 15 min 内附路由/gas/余额/nonce/journal/账本对账与录制状态，未决项不得填 0。

### v5 冻结 SHA 附件（授权正文绑定的完整 39 文件）

| 文件 | SHA-256 |
|---|---|
| ops/c2/liq/c020-config.template.json | `00efb16efa803532c00d2b1d16b365124603ba7c941017c793a4fa3d76b93ebf` |
| ops/c2/liq/c020_approved_v2/feed_conn_guard.py | `fe7d9e35aa1845a1d33c9da940c6c884efdcc0e74d25d0aee898cf0ee4a439a6` |
| ops/c2/liq/c020_approved_v2/feed_spill_queue.py | `9c9c8de1c1321d3765a3b25c4c2e18fe5ebda333a43111fc9cbc841519e3dacd` |
| ops/c2/liq/c020_approved_v2/r028_feed_provider.py | `210568effea4a3d04ed6bd19220357ec59950cb9f67fe87b6a6dc3479fc40dc5` |
| ops/c2/liq/c020_approved_v2/r040_sidecar_provider.py | `f0f4cc44d8168e270e0a13b038c7366dcb050a4fd82ea632b8b49d08d3ac3151` |
| ops/c2/liq/c020_approved_v2/r046_recorder.py | `0bf21cb6add351f048a1a067177ba0b4b63a5bca2cb5252528e82853094e1e60` |
| ops/c2/liq/c020_approved_v2/r046_runtime.py | `95d2f868205e7107531f1ce0161aef9fcff415c5680e7fb7b8c1a3c22380838c` |
| ops/c2/liq/c020_approved_v2/r046_triggered_mode.py | `f365828d31d8404c6b33ff54f58535e8d4e886c019102ab5ca4d1cbb77d67123` |
| ops/c2/liq/c020_controller.py | `8c1b9a2d660cf04366a4388272b2f2e58548207da72de97c439057e115bb8da4` |
| ops/c2/liq/feedguard/build_readonly_settlement_closure.py | `c953012603222cb73ee4bdb381b04ca5c4925c56e1043528bddbca477b66b1da` |
| ops/c2/liq/feedguard/make_c020_batch1_config.py | `90f8f66c2fa22903ca2d1f204f757c8b9d51e61417ef09ce1f69daac89d650f7` |
| ops/c2/liq/specs/C006-TIMED-AUTOFIRE.md | `1ff3e85d0eab3390fa10e50662b5e4bb90edf8047070017a86784ba1c4814073` |
| ops/c2/liq/tests/fixtures-c024-golden-event.json | `8ada22ada9ee381e85bd15389e2e67d93c1f5b1ddc943c8955802e9ccf00bf8a` |
| ops/c2/liq/tests/test_c020_controller.py | `c294ba75c50de8c447ee3b27f7f2dd8d492fc8e5b01ed461ccd903708f4f8842` |
| ops/c2/liq/tests/test_c020_production_e2e.py | `3fe005ee0d78ad471728dfc30eb108e06bacaf51c78923cc9b5a5f90ebf5ad5f` |
| ops/c2/liq/tests/test_c033d_runner_pins.py | `50e56c4b9e1cc46fcaabe9ef83e408e65f4015b96392e27bc0b4a39a0d42fb01` |
| ops/c2/liq/tests/test_c038l_closure_builder.py | `21e07220b9e3a36206dbfad3ec991fdd4d76516aec6c539f8819aac207fa63fc` |
| ops/c2/liq/tests/test_c038l_long_auth_pins.py | `9737ec9d8d1a935875fb317776e3a3bc2709782f48535a43f4820fd77272f05c` |
| ops/c2/liq/tests/test_make_c020_batch1_config.py | `0d916eb3d24295ee442fc9453a995919f8e16f0aee9d274fb7c3549e96aa3a83` |
| ops/c2/liq/timed_autofire/config.example.json | `0e65cc9753b35620e1cd32fabcb24e5c697e727558bd07c8647f58ca3fe1c54e` |
| ops/c2/liq/timed_autofire/mac-supervisor.example.json | `f481d68f610cc946437eae34a0ae69ecdd5f9db77609e01f19e9136902cdfd51` |
| ops/c2/liq/timed_autofire/supervisor.example.json | `1ceb020b1eb07450b2ebbe1e4ecd12dc4cb28fae51f5930ad51b7b129aba8f90` |
| ops/c2/liq/timed_autofire/test_supervisor.py | `c1a8a4ae8dd9ddee09758fe22dd28ab8652581f067cacd038e6ba426bf9c4f01` |
| scripts/liq_wsnet/r011_send_prepare.py | `06b158e6986b79601a137a1cf93366fb166b983bbfbda27432cfff5dd0974f22` |
| scripts/liq_wsnet/r028_funds_path.py | `d85b8ccfd25aa1ab82c0e0e1ac3de071aa5175299ed87262eac446147a3a4f20` |
| scripts/liq_wsnet/r028_trigger_runner.py | `139819a9a609f6d9771d31fc968e53f18f53984948a22905daff4556df5a7b76` |
| scripts/liq_wsnet/r046_refresh_preflight.py | `bdcf1440ecd688c1606fd78498c20de518f75fd31196b0087cf7affe1bbd8ad2` |
| scripts/liq_wsnet/r046_runpack.py | `31cf6294ff13b8192b47dc4381472a5281051b89fe39f3273f95bf838998e6ef` |
| scripts/liq_wsnet/r046_scheduled_probe.py | `707b3db04eba12e50f2606f9ef6d35b9fc0fc949e0fa96933c893d8a1edebab0` |
| scripts/liq_wsnet/reconcile_not_onchain.py | `da827ee478876a57ba255002ec14fa485fe0058bc996def214a54e07f60eeba9` |
| tests/fixtures/c033/feed-20261012T16-0000.jsonl.gz | `4badf470bd8bf02f02651802faf54705b4cbad0593675ee84a9d5fb5febc75cc` |
| tests/test_r011_send_prepare.py | `a49b3fdead45ffa493579a2999fecb343cc9f69d13a8bfd562ee8d7946e75c60` |
| tests/test_r028_trigger_runner.py | `39a45fa39a0303dbbaf56b17a88710294b9d2dfeb7958d9cb3bae0d47583bca5` |
| tests/test_r046_refresh_preflight.py | `b76916a2db93a3677807f9a037f11bdc1b33d64b6216600a39e5e53133f38670` |
| tests/test_r046_runpack.py | `16e6205613222fa6aeea19d7c14c7fcee44526f94d1b323cb4674f20a807aced` |
| tests/test_reconcile_not_onchain.py | `9a944baa9b0562113586c28cc8200987bbfc853e4f58ade8040ab779988caee9` |
| tools/feed_recorder.py | `38d55217bc4e8f95085f846b8e2933011d82b0aef83b2f03b0fc399abdee5c27` |
| tools/onchain_research/keccak_topic.py | `b34ea8620ccaa3a6597cbc68f88149ef8c51a1cc63607cc08b4ea25c3d67777e` |
| tools/r029_offline_decoder.py | `1a520307a723cf5d93cfadfdff4d1d83e8c0e2819be7beeaa820db8d91e328de` |


## PROBE-LITE v4 探针信封授权草案（16:49Z任务；待一级终审，尚未生效）
本节替代探针重型v5/v6路线，不恢复历史C020批次。v4代码、三路transport、StageA/B与offline join尚在验收；下文不是当前发送指令，只有用户本人在t2-liq贴出一级审定原文后才生效。源码SHA仅记录版本，验收后附完整值；本节不钉会过期的报价/账本快照。

> 【用户授权 PROBE-LITE 探针风险信封】我授权 t2-liq 在本人贴出后72h内使用唯一探针EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，在RH chainId4663仅做value=0、data=0x的EOA自转账，显式单路由集合为{rh_official,eira_az3,blockrazor_us}；本信封累计≤100笔且实际gas总额≤$1，UTC日gas≤$1、10/10规则至2026-10-16T23:59Z累计≤$3；按一级17:23Z已证历史累计约$0.064，余约$2.94大于本信封$1，本信封只依赖自有持久账本（已付+UNKNOWN最坏保留，不因重启/改码/换route重置），不依赖共享账本carry或原子更新。执行期限为本人贴出起固定72h，不继承旧v5的固定截止时间。信封内修码无需重新授权，改变EOA/零值/路由/次数/预算/窗口则重批；源码SHA仅保存运行版本，不作授权条件。
> 先StageA仅1笔rh_official，成功receipt、nonce与余额差核对：总feeWei=gasUsed×effectiveGasPrice，gasUsedForL1为已包含子集，不再加L1fee；必须余额before-after严格等于fee，且latest/pending nonce恰好比A前+1；任一缺失/不一致或UNKNOWN即停，不进入B，不依赖trace_block。A通过后，StageB按rh_official→eira_az3→blockrazor_us逐路显式运行，每路至多20笔、间隔≥30s；任一错误/拒绝/超时/UNKNOWN立即停，无发送重试、回退路由、跳nonce、轮换IP，预算不足可提前停止，不能为凑样本放宽闸门。
> 每笔签名前从官方公共RPC以实际交易形状取estimateGas，gasLimit=ceil(1.3×estimate)≤60000、maxFeePerGas≤0.05gwei、priority≤0.001gwei；估算失败/超限即停。美元预算报价运行时现取、来源可核、年龄≤300s，余额覆盖本笔最坏gas，已付+未决保留+本笔最坏成本不得超预算。key与EIRA header_file/BR bearer_file仅沿用受审配置的文件引用、闸后运行时加载，禁止输出或复制明文、签名字节。
> LIVE默认关闭；执行前复核候选、同一probe-wallet.lock与C006互斥、pending=latest及既有未决nonce终态、余额与本信封自有预算、NTP同步、原长录制持续写入和feedguard余量；任一UNKNOWN不开始。停机路径/home/ubuntu/ohio_research/control/PROBE_STOP及/home/ubuntu/ohio_research/control/PROBE_LITE_STOP，任一存在或检查UNKNOWN即停，旧哨兵路径并集保守检查；不自行移除STOP、不启动新feed或控制器，不手动重启录制，不绕过主机连接闸。
> 持久记录每笔真实NTP发送UTCns/monotonic、route/nonce/hash、脱敏响应、receipt块号/index、gasUsed/gasUsedForL1/effectiveGasPrice与结算费用；对现有长录制离线取first_recv/seq/frame，缺口/未同钟/未见hash保留UNKNOWN；对手2/3/4腿只统计有因果锚的trigger→arb，不将零值探针延迟冒充真实套利利润或全栈检测时延。
> 结束或停止后15min内只读收尾：每route实际attempt/submitted/onchain/error/UNKNOWN、UTC日/全信封gas、余额桥、pending/latest与append-only信封状态核对；能证0未决才写0，不能证明就保留UNKNOWN并停止新增风险，不自动重发/替换/转账。确认原长录制继续写入，不新增官方feed连接。本人授权只限此探针信封，V2真实套利另用独立信封，不混预算。

激活前t2清单：v4真实CLI/signer/三路adapter负例与dry-run证据已审；未来LIVE闸可用但现在off；key/sign/broadcast只读验收计数0；所有STOP/锁/状态路径一致，既有nonce257未决已合法收敛或保持阻断；本信封自有预算无缺口（不依赖共享carry）；StageA之前留余额基准与官方NTP；三route引用完整、无提交鉴权未知被假称PASS；源文件/日志版本记录齐全。当前任何缺项保持未就绪，本草案不得当“已授权”。
当前v4 SHA记录：UNKNOWN（待最终交付填写，不用v3 SHA冒充）；真实StageA上链证据：未执行。只有≥1笔真实最小交易上链后才可称发送演练通过。

## PROBE-LITE 探针信封授权——一级终审定稿（2026-10-13T17:34Z）
一级已通读 v4 源码（SHA b3f65384e363c23457a03fdea6a7deb6ed0bbb9a3b1d1ecb1a16dbda1c582514，148 行，28 tests，新机只读 dry-run 估算 0x53ff）。在上方草案基础上补三点：v5 遗留 nonce 257 结案、t2 可在复核后临时开 LIVE 并在结束后复原、记录最终 SHA。**用户本人在 t2-liq 贴出下面整段才生效。**

> 【用户授权 PROBE-LITE 探针风险信封·终审版】我授权 t2-liq 在本人贴出后 72h 内，使用唯一探针 EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，在 RH chainId 4663 只做 value=0、data=0x 的 EOA 自转账；路由集合 {rh_official, eira_az3, blockrazor_us}，每笔显式单路由。本信封累计 ≤100 笔、实际 gas 合计 ≤$1（UTC 日 ≤$1；10/10 规则至 2026-10-16T23:59Z 累计 ≤$3，已用约 $0.064），只依赖本信封自有持久账本（已付 + UNKNOWN 最坏保留，不因重启、改码、换路由重置）。信封内修码无需重新授权；改变 EOA、零值、路由、笔数、预算、窗口须重批。运行代码为 PROBE-LITE v4（当前 SHA b3f65384…582514，仅作记录不作授权条件）。
> v5 遗留的 nonce 257（rh_official 以 intrinsic gas too low 拒收、无 tx hash、链上 latest=pending=257）记为"未上链"终态，Stage A 使用当前链上 nonce。
> 执行前只读复核：同一 probe-wallet.lock 与 C006 互斥、pending=latest、余额覆盖、本信封预算、NTP 同步、原长录制持续写入、feedguard 余量、两处 STOP 文件均不存在；任一 UNKNOWN 不开始。复核通过后，允许把 probe_lite_risk_envelope.json 的 live_enabled 设为 true、allowed_routes 设为上述三路；结束或停止后立即复原为 false 与空集合。
> 先 Stage A：仅 1 笔 rh_official，回执到达后核对费用 = gasUsed × effectiveGasPrice（gasUsedForL1 已含在内）、余额前后差严格等于该费用、latest 与 pending nonce 恰好 +1；任一不符或 UNKNOWN 即停，不进 B。A 通过后 Stage B 按 rh_official → eira_az3 → blockrazor_us 逐路运行，每路 ≤20 笔、间隔 ≥30s。每笔签名前用实际交易形状取 estimateGas，gasLimit = ceil(1.3×估算) ≤ 60000，maxFeePerGas ≤ 0.05 gwei，priority ≤ 0.001 gwei；估算失败或超限即停。任何错误、拒收、超时、UNKNOWN 立即停：不重试、不回退路由、不跳 nonce、不换 IP。鉴权与私钥只按受审配置的文件引用在闸后运行时读取，禁止输出或复制明文与签名字节。不启动新 feed 或控制器，不手动重启录制，不移除 STOP。
> 每笔持久记录 NTP 校时发送时刻（UTC ns 与 monotonic）、路由、nonce、tx hash、脱敏响应、回执块号与 index、gasUsed、gasUsedForL1、effectiveGasPrice、结算费用；离线对齐长录制取首次收到时刻与序号，缺口或未见记 UNKNOWN；对手 2/3/4 腿反应时间只统计有因果锚的触发→套利。结束后 15 min 内只读收尾：每路 attempt / submitted / onchain / error / UNKNOWN、UTC 日与信封 gas、余额对账、pending=latest 与信封状态；能证明 0 未决才写 0，否则保留 UNKNOWN 并停止。本授权只限此探针信封，V2 真实套利另用独立信封，预算不混。


### 最终执行版本记录更新（c2复核；信封风险参数与一级17:34Z原文不变）
最终源码 SHA=297ec8b958a53a53651962a5fdb1aa7994187d019660b502fc16f239da813826（150行）；风险JSON SHA=92860a2334d6775984feb28762527b1d7826d8476f1f4e32d3c7bdd2a38b5a27，仍LIVE=false/allowed_routes=[]。在已审b3f65384基础上仅修hex文本key向Account.from_key的参数兼容与mock负例，不读实际key/不真实签名；预算/路由/窗口/次数无变，SHA仅记录不作授权条件。c2原29项测试全PASS，远端SHA核同，父窗口新机一次只读estimate0x53ec/上限27930/NTPyes/key-sign-broadcastfalse；见REPORT-PROBE-LITE-V4-C2-FINAL.md。此条仅记录版本核查；后续t2的RUN报告已记录本人信封输入后的预检，尚未StageA，见c2报告18:04Z更新。c2不下开批指令。


## V2 两腿实盘信封草稿（一级19:43Z L3/B.7；仅供03:30Z终审，未生效）
本节为候选授权文本，不是发送指令。生产reader publisher、最终组合源码/二进制/非秘密配置manifest、独立合约复核、完整golden与三类回放尚未验收；未完成前不提供用户执行原文。既有PROBE-LITE本人信封不包含V2套利权限。一级19:49Z转达的本人裁决已改为内容型验证：独立ACCEPT、真实录制golden与至少1笔真实最小交易，保留版本SHA绑定。

> 【候选：用户授权 RH V2 两腿风险信封】我授权 t2-liq 使用交易EOA 0x25Fdb76Eb2208a6f03231eF3FC8076cAbd316726，在RH chainId4663以ArbExecutorV2 0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D执行受审两腿原子套利。只用零本金闪电贷，不设单笔名义额度或库存上限；不得用执行合约原有余额补贴亏损，不部署V3、不执行未建模hook。执行市场/池/借款币及真实提交路由仅限最终受审配置的明确白名单（草稿候选rh_official单路由，待一级确认；不继承探针三路授权）。链上还款与利润保护始终开启，minProfit明确为借款币原子单位，按受审价格/decimals转换且至少覆盖3倍预计gas，缺价格或单位证据拒绝。
> 本信封从本人明确授权并首次通过激活闸后起固定48h；UTC日gas≤$3，整信封累计gas≤$6，已付+UNKNOWN最坏费用保留在持久账本，不因跨日、重启、换源码或路由重置，不静默开启新的48h信封。节点裁决固定为2026-10-16T04:00Z，不因本信封或爆发期权申请延后；裁决时由用户/一级处理节点，c2不得操作节点服务。执行起止T0/T1须终审时写入配置和报告。
> 授权钉最终源码提交、完整源码manifest SHA、Linux二进制SHA/features、非秘密风控/计划配置SHA及入口SHA（如下冻结表，由一级终审填写完整值；任何未填视为拒绝激活）。凭据与私钥仅运行时按既有文件引用载入，不写入命令行、日志或报告。运行默认LIVE关，只有本人在t2-liq贴出一级审定原文后才可在预飞通过时开启，结束/异常后恢复关；不得移除停机文件。
> 官方feed只消费现有受控reader；不新开feed、不手动重启录制或轮换IP。逐候选同时取节点本地和远程两份块末报价，记录实际可得state block/hash、开始/完成时刻、经济可执行性和失败原因；只有显式选定的一条路径执行，另一只影子记录，禁止失败后回退/双发。积压/缺口、信号源owner/epoch/单连接证明、时间域、新鲜度、canonical hash或nonce不明即拒新增风险并保存证据。
> 提交前估算gas并持久预留最坏费用；estimate失败/余额不足/额度不足/签名前STOP存在/50次受审窗口revert率>70%即停。gasUsed×effectiveGasPrice为实际费用，gasUsedForL1不重复叠加。未决nonce/回执超时/提交拒绝/链重组均停止并只读核查，无发送重试风暴、nonce跳跃或自动改路由；不得把UNKNOWN记0或擅自续开。
> 停机哨兵候选为/home/ubuntu/ohio_research/control/RH_V2_LIVE_STOP（非秘密目录），须最终配置与入口逐字一致、实际负例验证；旧/其他受审STOP任一存在即拒绝，不自动移除。结束核对逐机会漏斗、唯一hash的attempt/onchain/skip/revert/UNKNOWN、余额与token腿、每日现金桥、费用预算及latest/pending；不能证0未决/0残余即保持UNKNOWN并停止，不自动换币、提现或转资金。任何成交（含净负）立即报告。探针账与V2账、gas账与基础设施账分开。

冻结表（终审前不得当有效授权）：源码组合manifest SHA=UNKNOWN；Linux binary/features SHA=UNKNOWN；风控/plan/allowlist SHA=UNKNOWN；reader/publisher/wrapper SHA=UNKNOWN；STOP实际配置绑定与负例=UNKNOWN；T0/T1=UNKNOWN。当前仅可追溯实现版本：reader8f557460、cash0e1fe2a5；配对A/B及最终集成仍在途，不能以两个分支SHA代替最终整包。
终审检查：实际生产输入完整、单feed受控publisher、配对双报价单执行、三类回放保留经济保护、借款单位/minProfit、合约回调/收款/spender/初始余额保护独立复核、持久日3/48h6及跨日/UNKNOWN/熔断/STOP、golden回放原证、最终SHA与新机只读dry-run、既定复验规则、台账与余额桥均列PASS/FAIL/UNKNOWN。任何缺项不伪称ready；03:30Z一并交一级审，由一级拟最终原文给用户。

## 一级22:51Z新增条件（2026-10-13T22:58Z纳入V2草稿；尚未终审、生效）
V2候选和发送入口必须核同一官方feed的新鲜度证据：lag=recv_wall−块时间（或已证有误差界的块号时间换算）；lag>250ms、缺可信时间/精度/时钟/完整性即不产候选、不发送，记“无法观察”起止与原因，不把断流/积压当无机会。队列旧候选在发送前重核，不因恢复新消息自动放行旧输入；health_tick须记录lag/来源/观察状态，实盘机需CPU/iowait/读取循环1s采样。新代码与实际接线、部署状态目前UNKNOWN，LIVE默认关闭。
现金桥记账价格优先已证RH Chainlink ETH/USD聚合器，否则规范WETH/USDG池canonical块末中间价；只自建/家庭节点只读，记block/hash/来源地址/原响应与SHA，禁付费API/key2。池价标明USDG记账代理单位/来源，未知资产或读取失败当日bridge=UNKNOWN，不填0，不将记账源接到交易报价或经济保护。实际可用Aggregator地址未证，规范池只读模块在验收中。
一级接受L1为已证部分；对手2/3/4、全栈差、80–97ms拆分UNKNOWN冻结，不测距。真钱内容型验证仍为独立ACCEPT+真实录制golden+至少1笔真实最小交易，源SHA绑定保留；本草稿与探针既有61笔不能代替V2本人授权或最小套利成交。
