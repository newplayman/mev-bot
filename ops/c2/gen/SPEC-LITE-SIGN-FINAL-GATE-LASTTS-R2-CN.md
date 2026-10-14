unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
codex gpt-6-luna high 真实签名代码例外；一级14:30已准<=10行新窄补丁，仅写码/离线测试，不RPC/SSH/key/签名/广播/生产。已有541cea33一级代码ACCEPT被独立实STOP反例补充，修后新SHA再一级审diff。
唯一authorWT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/wt-probe-lite-money-b206f73f。所有exec显式workdir该绝对路径，所有edit用其绝对路径；默认root cwd另有错误未追踪旧lite，不读/不改/不跑它，不删除任何旧artifact。precise基541cea3327556d0080c6cb09b7a28224556e3387/source1c4f663ac3a0a4ec6f8e10844377ed07efeeba080e94292e825d830a83380020。
新scope只run()真实执行key载入后/sign之前再检查STOP两Path，存在则不sign不send；签前time.time()-end['ts']<=8秒，否则不签。两if/source diff合计<=10(计增删)，总physical<=150，不改pins/profit/fees/gas/R5300/14282/expiry/授权/nonce/Feefeed1230/最终normalpath/path字面量。
两实际counter必须从真实early→final→mockkey载入→拟sign路径触发：1 final段创建SEND_STOP或breaker，sign=0/send=0；2 wall_age8.01或慢key导致age>8，sign=0/send=0。原8回归全部同SHA通过，age8边界允许按用户原例语义；错误分母字段不能写0冒真交易数，真实网络/真实key全禁止，fakefiles全外置mkdtemp留存，spyAccount/UserEnvelope来源按已审fixture。可复用独立actualcounter里lateStop真实生产函数挂mock，不能patch整个early/final为PASS。
读独立报告 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-final-independent-c9d32d12/REPORT.md/actualcounter.py，与一级review末节 ops/t2/cgen/T1-REVIEW-LITE-541cea33-20261014T1426Z.md(在root WT)。反例只修这2项，独立真dry会验证key不载后wall余量，不能为赶时间放宽。
新唯一OUT/sourcepatch/两counterstdout+原8+exit/SHA/gitcommit/scopedclean/ROOT-REVIEW交付，14:40Z目标；源码冻结后立即停写。报告注明141物理压行残余二级部分接，不借格式做重构、不开第三同spec大轮。只是本已准新两行安全窄修，不是真钱包授权，真实执行仍用户t2-c112新原文。


## 最新覆盖规格：一级 2026-10-14 14:41Z（原 8 秒规格撤回）
只在唯一 author WT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/wt-probe-lite-money-b206f73f 上修改，所有 tool 调用必须显式 workdir/绝对路径；禁止改 root 同名旧 untracked 文件。基准4a3257193bed350207665537651986caee07c098。允许源码 diff 改动最多6行；不要重构、不要改 pins/费用/预算/授权/expiry。
final() 返回 last_ts=int(last['timestamp'],16)。run() remain<82 检查之后、dry return之前检STOP两个文件和 time.time()-end['last_ts']>6 ->Stop('SIGN_HEAD_AGE')；dry结果增加 sign_head_age_s。key载入后sign前只保留STOP复检，删8秒旧闸。
读取 ops/t2/cgen/T1-REVIEW-LITE-541cea33-20261014T1426Z.md末节精确原文。
反例：last_ts龄6.01秒 -> Stop且ledger不变/未载key；final阶段创建STOP -> intent前Stop；dry输出sign_head_age_s且<=6时PASS。旧8秒key慢例已被一级撤回规格替代，明确报告替代，不得把它仍须通过或悄悄虚报。其余原10项中有效回归全跑，新增反例计数与完整stdout/exit输出留新唯一OUT。fake key/sign/send可计数，禁止真实RPC/SSH/真实key/生产/签名/广播。提交只属于author WT的代码及报告、工作树干净，冻结SHA后停止写码。交付精确源码diff行计数、commit/sourceSHA/pinsSHA、反例key/sign/send/ledger变化计数、完整输出。
