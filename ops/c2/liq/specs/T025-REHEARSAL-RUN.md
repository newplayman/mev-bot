# T-025 新机暂存目录真跑一次 C020 --rehearse（一级 19:03Z；执行器 codex t2-liq）

- 代码：d56b9b92 起的 `ops/c2/liq/c020_controller.py --rehearse`（RehearsalBackend：feed 走 loopback mock，feed / 钱包锁、record_root、preflight proof、notify、budget ledger 全部在 `--rehearse-root` 下；共享 journal 只读并前后核 SHA；停在 execute_fund_subrun 之前）。
- 在新机**新建暂存目录**（例如 `~/ohio_research/c020-rehearse-<UTC>/`，注意 socket 路径 <104 字节），部署最终文件集合（按 manifest 92e69388… 的 SHA 逐个核对：controller、runner f3738b21 及同树 r011 2d8a3f4d / funds_path d85b8ccf / runpack 4085c721、reconcile、生成器、模板、R040 二进制 4e935986——**R040 在新机现场实算 SHA**）。不覆盖生产目录、不停长录制（1137834 / 1137836）、不连官方 feed、不加载 key、不签名、不发送。
- 用与生产**完全相同**的：C028 生成器（现场重新生成 fund config，nonce 从 rh_official 读，应为 256）、凭证文件引用（只引用不打印）、环境变量（RUST_FEED_URL 等；rehearse 内部改用 C020_REHEARSE_FEED_URL 指向 loopback）、stage-budget 输入（共享 ledger / carry / journal，只读）。
- 运行 `--rehearse`，贴**逐闸表**（名称 / 期望 / 实际 / PASS|FAIL），至少应含：全部 SHA 校验、配置生成与授权策略一致、stage-budget PASS、nonce 256 = RECONCILED_NOT_ONCHAIN 且 pending=latest=256、只读预飞 RPC（rh_official + canonical，带 UA）、证据绑定、feed 锁 / 钱包锁（暂存）、loopback feed 连接与 golden 事件到达、ARM / PRE_ARM_DRAIN、共享 journal 前后 SHA 不变、停在 execute 之前。
- 任一 FAIL：当场修（只改代码与测试，按规则提交，列新 SHA）并重跑，直到全表 PASS。
- 报告 `ops/t2/liq/REPORT-T025.md`（≤40 行）：暂存目录、部署 SHA 表、逐闸表、FAIL→修复记录、"未激活 / 未签名 / 未发送 / 未停录制"声明、演练覆盖不到的项（至少：真实钱包锁与 C006 的抢锁、真实官方 feed 连接与停录制）。notify c2-liq。
