# 一级12:46Z：新config无豁免，生产路径直验+同SHA真实>=65min
本项承接C038-L资金路径例外t2-liq codex luna。只候选/测试/隔离只读演练，不实际激活/签发/动feed录制/生产锁/secret/AGENTS。
1. 列旧a11b到新config逐键diff；fixfeed_lock=/home/ubuntu/ohio_research/liq-feed.lock、wallet_lock=/home/ubuntu/ohio_research/probe-wallet.lock、probe_stop=/home/ubuntu/ohio_research/control/PROBE_STOP。程序和配置输入中的生产路径必须逐字等于固定清单，rehearse/activate两侧同一闸，改错就拒。
2. 新增逐字路径闸与只读production lock证据：存在/所有者与持有进程(fd/fuser/metadata)，不open内容、不获取/释放这些锁。新哨兵只读exists；旧哨兵单测+live并集保留，演练不得访问secret旧路径。
3. 演练不得覆写live config任何路径；fake feed/本地socket/隔离证据只能作为显式rehearsal内部资源，不能让config指向rehearse锁后假装直验生产。检查当前prepare_fund_subrun有flock获取钱包锁的逻辑，rehearsal必须跳过该真实获取路径，用只读闸替代，且stop_before_execute/key/sign/send阻断不变。原演练对lock/sentinel覆写是本次根因，要有单测证明config bytes/路径全过程不变。
4. 增加缺路径/错路径/生产锁检查UNKNOWN/哨兵存在/同时旧新marker以及rehearsal生产flock调用即fail测试。rehearsal生产只读锁holder可为现有录制器，不要求0feed，不动录制。生产activate仍按用户本人授权的接管流程与独占闸执行，未授权禁止。
5. 更新全代码/manifest/config/test pin后冻结所有SHA，跑新config首次完整隔离演练至少45闸/20官方、sign/broadcast/external feed=false。从该次结束UTC起真实3900s定时只读二次预飞，所有运行代码/config/manifest同SHA，任何漂移拒；本次不豁免测试变动，冻结后不要改。复制所有原JSON/首二timestamps/壁钟elapsed，挂timer+退出通知。
6. 任何一项失败即fail-closed，不重启生产/变auth/扩大预算。C038旧候选/a11b与旧manifest例外只留历史，不能代替本次65min。v5原文需等本次全通过后c2新SHA写，当前不得给用户贴任何草稿。每阶段REPORT-C038-L更新并通知c2；主分支代码只显式自有路径，等一级审不要自行整体提交。
