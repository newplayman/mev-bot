unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
执行器codex gpt-6-luna high（部署代码例外），只离线准备新控制器与测试，不SSH/RPC/key/资金/生产，不运行apply/preflight/monitor。
参考作者WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-observer-paid-mainpath-code-20261014T1241Z，冻结e5a390db1642252d5c039f0043f33811c5216a21；源模块全部新SHA实际算，107行计费core、日95k次20CU/1.9M/$0.57/月本月10总月17/余额<=2/50&80alerts/00:05二本账，不修改计费/observer源码。
仅创建自己新独立WT（以e5为基）、branch、OUT（外置onchain-research-data/gen/c2/c112/下新唯一目录），不要改其他WT/branch。先读旧fc57cb574f7f373b22dbe414f6156d675ecbdc30控制器/tests及root修正版 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-drpc-10usd-20261014T1057Z/deploy-r2/root-init-fix-73886b60。必须修pkg/__init__.py不重复写tools init。只允许部署helper+测试，原观察/计费码保持e5。
实际新现场root13:21Z已0RPC SSH核：原付费PID55624停/proc不存在，cursor52595089，gaps6（含C [52591392,52594924)），S0 3696337/908277活，U26D599177独立不能按新机/proc核；canonical原observerfile仍5ead5c44（原版未覆盖），实际上一轮 module source afa07f31eed308f7c29e5b129fae3c373dcf275ae85df0b224ef67d46f26e6e5，部署runID observer-paid-drpc-10usd-20261014T1057Z-root-initfix-73886b60。在新run别重用旧4160360/52591392/gaps5。
最新授权一级12:41已准：paid head/logs2-20batch/eth_call；receipt清算只公共；部署只在root R10出原文或转lite之后。root会独立成本验收，未PASS不部署。新重启head-20，停机[52595089,target)追加gap D/UNOBSERVED_STOPPED_20261014D，老gaps不删，保全部旧cursor与profiles/modules/ledger/runtime/out，精确PID/argvSHA漂移拒，不启动S0/U26D/S1。
新控制器生成唯一profile引用旧key路径/home/ubuntu/.secrets/drpc_base_free_url（0600，只按路径，绝不读取复制打印）；旧CUledger路径/home/ubuntu/base/c112/observer/ledger/7dc1cd6c-58f9-42ca-a59a-9b3d597e1b26/ledger.jsonl，已追加paid历史，不用原514seq/anchorSHA硬编码。现场只读完整重算anchor，用新7元_read_ledger验证历史和prefix/hash后登记新profile，不能重置ledger或收费。资金proof原SHA a2c5fd961be4080dfd610a23eb9597e9b204505cac72ee54412e3ae0714f99a2，root会补12:41方法scope授权证据；方法价格均20CU，别用head10旧价。
10min监控实际22次最多公共head(与S1共享1rps)原窗口600s/21采样，返回每点真实head/cursor/HB age/lag/gaps/paid metrics429/status/pauseddispatch。要求lag<150且趋势不升、paid429<=1%/pauseddispatch0、gaps仅D新增且prefix不变，HB age<30s/进程活；失败TERM精确自己的observer PID、保现场、ESCALATE，不自动重启、不回cursor、不删gap。停止处理可有一笔已inflight，尾metric与窗口分母区分。警告paidfamilypause会failclosed停，此风险要报告。
准备付费status helper新7元账兼容+只读sync新PID配置/primary_source.json更新方案；只有root部署后落实它们。原prelaunch R5/work/529guard/manifest都不能改。生产端只会由root按条件启动，执行器不做。stdout/exit/SHA+反例测试逐项提供：pkg重复init、PID/source/cursor/gaps漂移、CUledger坏/anchor/旧史不重置、protected二机边界、newgap前缀、监控TypeError显式失败并stop、不碰私钥。全套旧45意义测试结合新mock，新产物只open x/mkdtemp留存。
交ROOT-REVIEW.md/REPORT.md/控制器raw+样例plan、SHA/commit/status。13:50Z内，轻量<300MB，不后台长跑。禁止通过UNKNOWN写PASS，不把配置method帽当实际需求足够；代码safe先交，模型LIMITED/root独立仍待审。

root T102复核追加：正确unique FAILED_STOPPED active快照由root现场核后生成，别用Mac WATCHING primary文件；rev3须600s有界startup readiness（精确PID/HB>=deploymentUTC/cursor推进/age<30/datafreshtrue；失败stop保，无新RPC），完整600s/21样本/22head从ready后开始，原60+boot stale→ready/timeout/oldHB反例。e5源码不改，overall429所有paid发出，不剔低n方法。
