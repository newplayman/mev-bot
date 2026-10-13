你是三级直接代码执行器，不是二级；仅执行本单，禁止再委派、禁止改TASKS/AGENTS/其他人的分支。
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory 或 TempDir Drop 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff。临时目录用 tempfile.mkdtemp() 或 Rust keep()/into_path() 只建不删；命中自动清理时交执行器机械替换后复跑，实质内容按原证据保留。

新独立目标：将已经两轮冻结的typed guard、UTC现金producer/adapter和当前receipt接线合成一个可审查包，并接上现金配置读取。资金路径例外：codex gpt-6-luna high。18min短单，实际启动时二级给UTC截止/guard；到期交部分原件与真实后台PID，不陪跑长编译。

工作根 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004；新WT wt-liq-rh-v2-final-cash-bundle-20261014，branch liq/rh-v2-final-cash-bundle-20261014，base ea0f271f。不在其他WT编辑，禁删除/reset/forcepush。
现金WT wt-liq-rh-v2-daily-cash-wire-20261014 已完成：源码提交按序23e0cf78、1aacf378、1d82e372、6e7f0090、b6bc75bf；可以cherry-pick这些源码提交，报告提交fad348a3非必需。保留base中shared receipt API/typed proof/paired quote/owner lease。lib与runner冲突按两功能都在解决，不退回任何旧实现。
receipt WT wt-liq-rh-v2-receipt-ingest-20261014 正在R2，到23:02:35Z；不要编辑/等待/轮询它。先做独立cash wiring与整包，接二级后续提供R2明确提交再合并；R2未交则明说尚未纳入。

现状：cash adapter b6bc75bf本地7PASS，包含UTC日界selector/合格price artifact body SHA与EIP1898余额；runner固定produce_daily_cash_evidence(None)。adapter是规范化artifact reader，不是实际价格采集器。真实USD源、外部流/退款分类缺失，禁止自造verified flag/恒定ETH价/用probe钱包代替trading EOA。
1. 默认禁用的cash配置必须从实际RunArgs/CLI读取，先validate固定chain4663/executor/EOA/source/root/hash，缺失返回UNKNOWN、不得开启LIVE/新网络。
2. 只在已有runtime receipt aux只读RPC接口做daily input读，开盘/收盘点使用adapter，原件引用实际配置。保持gas只在EOA余额扣一次；事件收益/fee/external flows未独立完备，不造完整证书，不认净收益。
3. 从实际runtime callsite走配置→reader→producer→durable daily ledger；去掉恒None但不补假经济输入。合法完整mock fixture可PASS，不完整价格/边界/分类实际runtime应UNKNOWN。本单不是第三轮返修同adapter/guard算法，保持原判据不变。
4. 最终源码+运行配置manifest全包冻结，AMD测试前后核同；原cash6+adapter7、typed公共拒例2、receipt9、owner E2E等相关回归和bin检查分别正确feature（live/test-mock互斥）给原始stdout/真实exit。现有出错要保留，未完成不要说通过。
5. 可用真实录制golden证据只允许读取AMD现有cache /home/d3/mev-research/liq/probe-join-hour18-20261014 以及stage-backlog/stage-header-bracket-v2；不新RPC/WS。真实探针只证明非套利receipt的UNKNOWN/拒绝路径，不能当V2最小套利成交。完整正例golden缺证照实写待后续。

硬线：不得读取secrets/keys/wallet内容、不真实签名/send/deploy/LIVE/删STOP/启停生产/feed/录制/碰节点~/rh/家用路由。只代码/mock/离线，MockSigner无真钱。禁止任何文件删除含TemporaryDirectory清理/脚本rm/unlink。
Mac只小读写，每进程≤300MB；不跑cargo。重测试ssh d3-111-claude的独立研究目录，nice10、prlimit --as=4294967296、jobs1/线程≤16，复用已有/data外置AMDtarget时不能改他人源码；实际总RSS≤8GiB。每个后台build记实际PID/命令/截止/退出守护/日志，不模型空等。所有临时/target在外置盘，不能Mac主盘。
报告 REPORT-RH-V2-FINAL-CASH-BUNDLE.md ≤20行，首标签、commit/clean状态、source/config/bin/manifest SHA、原tests/exit路径、真正接线与UNKNOWN、无生产动作。二级验收后才可认实现范围；实盘需要一级审+用户本人t2授权，不能用报告授权。
