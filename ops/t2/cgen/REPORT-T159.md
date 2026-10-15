[ESCALATE] T159 独审14119 runtime通过判词拒收；漏唤醒因worker抢写ENDED与guard/watch碰撞已定位。

2026-10-15T04:47:27.954077+00:00。收一级04:46催接，未按15min及时验收，现补核并续推，不再等待。
- worker自行生成ENDED(status=COMPLETED、无exit_code)。watcher读该文件后helper报missing completion/deadline evidence，未投递任何渠道；guard实际wait后open x同名文件FileExistsError，退出前也未t2-notify。DUAL-WAKE-RECEIPT不存在，不是已投递却未处理。
- 原guard.stdout、dual_wake_watch.stdout、ENDED.json+probe.py末尾写ENDED原代码均留证，源头是worker可写OUT与supervisor回执同路径/同文件名，而非tmux/配额问题。
- 独审probe.stdout实际TypeError：构造用output_dir而源仅out_dir/runtime_dir；REPORT写startupstopTrue而RESULTstopFalse，时钟返回早于start计数0却判PASS；CASE02/09数字脚本硬编码，802块号冒数量。runtime PASS拒收，保留20CU映射与条件算术，不采完整安全/成本准入。
- 候选6a7afe/21f2尚未独立通过；不能部署/试跑。两作者轮PARTIAL已收口，不第三同代码spec；只作必要机械边界小修或新成本优化scope。
- 将supervisor实际进程exit证据放worker允许OUT之外的唯一控制目录，禁止worker写；guard完成后只消费该proof双投递，旧ENDED原件不改。必须实测worker伪ENDED碰撞仍有真实exit与双通道回执，不能只改文档。
- R5最后209/300余91/24未用，S1 ff/caeb保持、真输入/full dry未齐，新机observer209868仍停，LIVE未放行。
