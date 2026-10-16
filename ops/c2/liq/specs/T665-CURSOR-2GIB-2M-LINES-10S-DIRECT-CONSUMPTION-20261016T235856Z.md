# T665 cursor扫描资源策略：本批窗口有界余量，不追快照少量加帽
新gpt-6-luna/high，T651作者自然退出后控制器才启动，不并写/不强杀。旧ROOT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t651-t650-merged-capacity-linux-c4-clock-same-author-20261016T232251Z/evidence；你的ROOT/OUT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t665-cursor-batch-window-bounded-headroom-luna-high-20261016T235856Z/evidence，TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t665-cursor-batch-window-bounded-headroom-luna-high-20261016T235856Z/tmp。基于T651最终冻结candidate/src，不用旧T641/650回退。只复制必要当前源/小型映射，不复制整个test-artifacts/巨数据/cache；旧件/失败保留。

## T1K本轮原文实际事实/策略（直接消费，不靠queue）
Root23:56:41Z实盘只读：events已147638656B，超过T651当前128MiB(134217728)，所以128仍不能实际起跑；账本/nonce320/余额全不变。别再仅追当前快照加一点：允许仅cursor扫描资源策略预留至本批窗口的有界余量（候选上限2GiB、2,000,000行，仍stream，保留现10s硬截止与原300ms/资金帽）；需按>=当前147638656B明确合成规模验证，超界仍拒绝，不分配整份日志到内存。不改真实日志、不开新候选优化。实机cursor性能须在一次genesis前独立只读预检，避免日后改digest重建；这不是生产执行批准。

## 最小实现范围/硬界
T651当前r7_batch.py:379实为max_prefix_bytes=128*1024*1024/max_prefix_lines=131072，这个值确不够，不能以100MB benchmark已过宣称解决。仅资源policy上限改为2*1024**3（2147483648B）和2000000行；允许配置收紧不许超过；保持10000000000ns扫描硬截止、现单行界/流式64KiB块/同O_RDONLY NOFOLLOW FD/dev-inode/完整LF/prefixSHA/原clock/排除语义/原300ms不变。原资金caps/ninepins/税接口/签名意图/nonce/广播/回执/STOP/C4/LinuxART逻辑不得改。policy schema和报告同步，不以自动加帽/反复recursor/全文件read/mmap整份分配绕过。旧prefix只PRE_ADMISSION_UNATTEMPTED，不settled不计20。
最多沿原三个源测试文件：r7_batch.py、r7_extension_bootstrap_once.py、test_t638_startup_bootstrap.py；此任务应只需r7+专项test，bootstrap未改则原字节复制。其它source必须全同冻结T651。数据schema/manifest/报告不是隐藏新代码。新ROOT隔离，勿回退别人/旧版本。

## 明确>=147638656B合成容量实物
现只有真实first10 10972066B/6671行/SHA dfea1b7cfe4157d85647b93487404a9ae95bcea21d88f17349de5b9cef4b98ba，以及T651100087488B合成集，不冒当前实盘日志。复用T651已审变换/生成器，仅在现OUT生成一个>=147638656B、完整LF的SYNTHETIC_SIZE_SCALE，保持真实row结构/clock顺序/boot/prefix语义，不mock解析/clock以取绿。清楚源SHA/变换/输出SHA/bytes/rows/maxline与生成命令，峰值内存/耗时实测记录，生成数据和扫描测量分开，别把生成/拷贝当cursor时间。无需生成2GiB实物；2GiB/200万行超界拒用独立有限fixture/策略解析负例测，不分配整份2GiB。
真实StartupCursor一次流式扫描>=147638656B，原始stdout/stderr/rc、elapsed/ru_maxrss；必要main衔接可复用T651未变逻辑测试，别重跑所有旧半包。超bytes/lines/10s、坏clock/换inode/半行等既有负例若源码未变可原SHA引用；新增2GiB/2M边界和被收紧policy拒原128场景需实际断言。保持T651现有live follow wall+mono防回拨不回退。Mac离线不声称Ohio性能PASS；未通过仍保留NOT_READY/具体瓶颈，不调资金闸取绿。

## 实机只读cursor预检依赖顺序，仅准备
在实际一次genesis前必须对最终冻结扫描生成器/策略在实盘现日志做独立只读性能核，再批准一次genesis。只给具体调用链/有界输入路径/精确argv草案与0key/0钱包锁/0写生产日志/0账本/0RPC的边界；如当前CLI没有安全独立入口，提出最小readonly harness源码范围供T1审，不擅扩代码/SSH，不以真的readonly全sender必须genesis来重建循环。预检可读实际实时增长源的固定当次LF snapshot，同FD不修改offset年龄，是否生成本地out须明确供T1批准。当前不执行实机，不创建genesis或ART镜像/布包。
保持依赖：最终sender（tax修复亦尚待）冻结+独审+T1代码A审 → cursor实机只读性能先验 →具体一次genesis代码/配置/argv审定+T2 R7原文自核→实际genesis→真实副本readonly→最后资金终审。不得把当前组件提前建账，不新增用户贴授权门。

交源码SHA/diff/资源schema、>=147638656B合成原件+容量测量、专项测试raw、其它冻结逻辑/9pins未变证据、实机precheck精确准备方案、MANIFEST与REPORT，按真实未就绪项写。仅本地fixture/127/UDS，0SSH/RPC/生产写/key/签发；工具<=200行/12KB，不另委派。三旧稿保留。不要输出所有历史日志或复制整个仓库。
