禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录只用 tempfile.mkdtemp() 只建不删。
T225 你是一次非作者agy high，按用户B类审sender方案C baselineff7810b5→553cb746。**不用工具/不外读/不运行业务，只审下面完整diff+关键函数+测试源+真实原测试输出+root6个纯验证反例。直接结构化书面意见≤1800汉字。**0RPC/0网络/0SSH/0keys/sign/send/0源码改动。不算你重跑了测试。用户允许只审源码和原输出；root短纯validator探针为实际0RPC。
目标：核仅4允许文件、保3块/6s/30s/STOP/原帽，dry/send共用签前核验，H/B/C/N严格分开，独立header0或1请求、6/7MC3布局+原5槽/ABI/代码hash原闸完整。与T220设计比较，不看实现者结论当真。
**先机械安全扫描**：新test_scheme_c_t220.py实际7处TemporaryDirectory会自动清理，按用户澄清只需换mkdtemp保留后复跑，不因此否掉实质内容，也不要运行原清理测试。当前source/test均保原样没有替换。若需重跑是后续t2任务；不要把它写成资金代码拒收的唯一原因。
重点独立判断：check_scheme_c_candidate是否从raw log address/topic/真实ABI主体证明同market/borrower，或只相信额外decoded字符串。root6反例的foreigncontract/unsupportedtopic/rawforeignmarket/rawforeignborrower/missingtopics全部accepted的事实是否违反批准的“真实同块同市场/borrower日志，禁止借壳”？基线候选Repay正确Morpho地址/4topics，变更只在raw address/topics。不要默默加新RPC/扩用户scope；如为漏洞，给具体函数/最小测试翻转与建议t2窄scope，不写资金代码。来源route_audit是本地字符串记录，可审计链路须真实产生，不能把字符串相同当网络独立实证。
检查unknownhealthfamily/reuse/公共provider固定、公私429共享暂停/预算路径的原语义。dry/send AST位置测试不等于真实_submit_fast实际sign/send反例，未执行的就写未测，不假称全路径过。原8个单测输出不等于实盘预飞；真机演练未运行，S0证据桥是新范围尚未批。
B只审这一次，不自动补第2轮。输出可以REJECT，要求证据具体可翻转、分实质bug/机械test问题/未实测局限；别把缺运行批准当已跑失败。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。

固定内嵌原件: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-sender-t225-independent-nw7lifoc/SPEC-AND-EVIDENCE.txt
