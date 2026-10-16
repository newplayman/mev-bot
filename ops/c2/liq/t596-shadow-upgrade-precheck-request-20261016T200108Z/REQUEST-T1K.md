[ESCALATE] T596 → T1K：T570 ARM 影子升级预检请求；当前只拟命令、未部署未启停

目标 `ubuntu@18.188.1.151`。请一级读取本请求与 EXACT-COMMANDS.json 后，通过 t2-send 交 t2 做“新目录暂存 + 只读预检”。预检 PASS 后另批切换；本请求不是重启批准，也不是 FINAL-BINDINGS/签发授权。

20:01:20Z 实际只读复核：生产 native 账本 11 行、SHA `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`；EOA latest=pending=320；余额 1797424455911195 wei。旧影子 PID2463797（exe 为旧 g31d，start_ticks=40567736）与 Base/S0 PID3696337 均在。全机两端口 ESTABLISHED 各1，socket inode 均归属于2463797：9642 inode26297876、8548 inode26297880。不是零实例/零连接；未广扫进程参数。此证据证明已知旧实例占有这两连接，不以未扫描进程充当全机隐藏进程证明。新预检 BASE 尚不存在。head age0.192s、load0.24；磁盘可用9546018816B。已只读核旧二进制4b8eee4d、启动器ba802ee3、config232f88fa、四输入与本请求相同；shared connector 两账本9/6行、无永久停行，旧BASE无永久停旗。

独审原件已提交 ART `e101108d92a2cfeed425487d789a4094cccbb65e`，路径 `ops/c2/liq/reviews/C2-T590-PRODUCER-NONAUTHOR-20261016T200108Z/originals/review.json`，review SHA `507e7273582114989089c77a6eb5492fcef67ed53e291db4a6bbcf65cbe8b7db`，ACCEPT仅组件，T590原件不改。T1K已核258源/326证据/36条真实FULLEXEC0 NODESTATE通道。本请求把原件与 CLI 正反例全部归档到该独审提交；不借旧T565批准旧包。

冻结材料：
- source258清单 `019c5ba23658dc720e6b3f870c86cef676a1fb47965d095bf790f42203d64306`；evidence326清单 `a0cc87692f74e4a56974db6b2c30b76de507101a94b178bdc9dcbd5ff034fc93`。
- ARM `8b4ee0279baadb4ee4fb8a4bbb701892123b1592b138992253dabed6fd8c1fd1`；T570原包SUMS `947ab63e945cb8aaf776efa9590eff0c39a157f67e5bfaca41ea779c585c40fd`。原包仅含新二进制+源清单，部署层另套用现机已审启动器ba802ee3和v2 fee5595032f；二者逐字同旧实机。本请求部署SUMS `f7d6a02a86a2aff0fc5730b5f274063ad50b2ab548d7ba5954258991a257b579` 与原包SUMS分列，不伪称同一份。
- universe `8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e`。
- evidence `9e8b2dfa350048573cf1d484d633a6be98b31ef13af9989e850447cd91e3944a`。
- layouts `a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832`。
- tax `c6e5d317ed2f2c3e6ea910bef9b4cf4bbe6a49a43c76d3e1975199729e4450ff`，仍为观察用TRANSFER_SCREEN、production false；REQUIRE_ELIGIBLE=0只准影子，绝不形成生产零税资格。

暂存方案（仅未来 t2 预检阶段获一级派单后执行）：
- 新唯一0700 BASE `/home/ubuntu/ohio_research/g31e-20261016T200108Z`，48字节；最长UDS96字节（见精确命令JSON实算值为准，均在59/107上限内）；旧BASE与旧run均不覆盖。包解出bin/config/materials/runs/logs/preflight，run为空；当前本机未创建该远程目录。
- 完整本地payload `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t596-payload-20261016T200108Z.tar`，20224000 bytes，SHA `44307815edde6cca9bacb5537eabfa1f8e939d53254eb4607c45c7c9d61b9e7f`。离线逐tar成员核对部署SUMS通过；不可在发送端重打包后沿用旧SHA。
- 预检仅新BASE写取证输出；原启动器不执行。实际ARM `--help` 用 strace（socket/connect注入EPERM）证明0外连0key-open，正常研究进程不开。读取既有两连接归属/已知PID/账本及4次自家节点只读；不探测9642/8548，不开feed/WS，不读key，不取钱包锁，不写生产账本。
- 新conf `4d03fb9cdd9f324b91caa2231d45e88a6ad9c561523627fc2a37efe9150af270`。只把四输入路径前缀换成新BASE；其余配置逐字相同：FULLEXEC=0 / NODESTATE=1 / receipts / REQUIRE_ELIGIBLE=0 / 仅自家节点9642+8548+8547 / 共享原host-ledger / nice10 / RSS1200 / 1h rollup。先核当前资金/PID/四输入与本次原件一致；不符立即报一级，不继续切换。

精确argv全部在 `EXACT-COMMANDS.json`（staging的stdin文件、SHA也已填实）；启动原argv单列 `PREPARED-START-COMMAND.json`。JSON中stage、preflight、later_switch、later_rollback均显式 execute_now=false/需批准。t2应使用结构化argv与stdin文件，不手改参数或重新引入旧样例。

切换仅后续批准后：先复核旧PID exe/start_ticks和上述原件、Base3696337；仅TERM2463797，等待已知旧PID退出及两端口ESTABLISHED均0，再准原样执行新tmux argv一次。任何身份/永久停/节点健康/资源/共享连接预算异常即停报，不KILL升级、不pkill、不自动重启。现有旧两连接属于预期，不得在旧进程仍跑时假报0或直接开新进程。旧run和日志原样保全。预检不使用旧“connections0”门，清零只属于后续切换前置。

回退不是自动兜底：须先报一级并另获回退批准；确认新实例退出、连接均0、Base在、旧二进制/config/四输入原SHA、旧/新/共享永久停均清楚后，才用所列独立rollback tmux会话+旧启动器生成新唯一run；不覆盖任何旧输出、不删旗、不重置共享连接账本、不改live配置或钱包账本。若有PERMANENT_STOP，保持停止交一级，不借新BASE绕过。

监护：按 `WATCH-CONTRACT.json`，9642/8548各1、submit0、首10min每20s采RSS、T+30/T+60报OLS、6h汇总。submit≠0/连接>1/RSS>1200/load>1.8连续3次/永久停/节点暂停>60s即停且不重启；30–60min OLS>1MiB/min时RSS≥800停。FULLEXEC DIFF只记录。截断率报告、不恢复已被撤销的<50%闸。监护由获批切换环节安排，本轮未改现有监护/cron。

原件：originals/live-readonly-retry.stdout.json（成功）与old-file-inventory.stdout.json；首次SSH ControlPath空格解析失败原件保留，该次未执行远程命令；随后正确加引号的同一只读命令成功。LOCAL-VERIFICATION.json为本地打包核验，不冒实盘预检PASS。

交付停点：C2本轮0远程暂存/0启停/0live配置改动/0锁账STOP写入/0key/0签发；等待一级自行把预检请求交t2，之后以真实预检原件再申请切换。无需用户重贴既有R7。
