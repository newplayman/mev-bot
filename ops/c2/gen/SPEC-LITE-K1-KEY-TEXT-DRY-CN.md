unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

一级16:00已准：codex gpt-6-luna high真实key/发送代码例外，只写码+离线fake key测试；禁止SSH/RPC/production key/真签名广播。所有exec显式唯一authorWT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/wt-probe-lite-money-b206f73f；所有edit绝对路径，不能动root旧同名错误untracked文件。基准5bdf3f465555e070c245719333c2dc402ec5ce60/source78c4a5f6。
核心钱码只允许<=5个逻辑源码行触碰（最多1新增4替换；git diff须给增删计数，别解释成重构权限）：
1 key读取改Path(keyfile).read_text().strip()再Account.from_key，不能再raw bytes；
2 在fresh/STOP闸后、dry return前新增仅dry且keyfile存在时load key并compare address.lower()==q['p']['owner'].lower()的条件，失配Stop('SIGNER_MISMATCH')，不写intent不签名不发送；dry返回加入key_owner_match（未给keyfilefalse，给了且owner匹配true）；保持原no-key dry可运行，但不能当本轮带key真实预飞PASS；
3 ROUND改为S1-PROBE-LITE-K1-20261014T1600Z（auth()字面量），GAS改为/home/ubuntu/base/c112/staging/s1-probe-lite-k1-money-20261014T1600Z/ledger.jsonl。旧账/home/ubuntu/base/c112/staging/s1-probe-lite-money-20261014T1340Z/ledger.jsonl已有baseline+intent，永不修改/删除，不在Mac/production创建新gas账。
4 其余费/.03/.10/余额40/净亏10/日4/142/82/300/expiry1792022340/两STOP/URI两个免费endpoint/1.15/last_ts<=6/lag<=3/pins7a05/baselineec0b/calldata和目标皆不动。原R5当前121/300余179，预算原文门槛163vs164已交一级另裁，源码不得为了此算式改任何预算闸。
测试：复用lite-http-ua-r2-fxbp8u4d最后12有效全回归到新唯一OUT（若旧authround字面量需相应测试更新，明确不是改授权生产值）。新增使用真正eth_account Account.from_key的合成hex私钥(非真实钱包)验证.strip后的文本32bytes hex能derive正确mock fixture owner，旧read_bytes同材料真实抛长度错误；dry带key match完整真实production early/final+mockHTTP路径，sign调用0/send0/newgas账无/旧GAS fixture hash不变；mismatch/错误key格式至少2负例签名发送0；no-key dry字段false；sign前STOP回归保留。不要print任何fake/真实私钥，spy只type/布尔/计数，测试全部mkdtemp外置留存，脚本/stdout/exit只新路径。不得hardcodedPASS或patch整个early/final/rpc绕逻辑。
额外验证helper（钱码5行限制与独立只读helper分开计数）：root旧dry审计在install_signing_guards里会deny Account.from_key，因此本轮不能照搬后谎称key检查通过。请在新唯一OUT准备一份只读审计wrapper供t2自起(你禁止实际启动)：只--dry-run --key-file环境中的路径引用/--rpc公共白名单；验证源SHA/manifest20pins；允许指定既有key文件精确路径O_RDONLY、stat0600不跟symlink，仅Account.from_key可derive一次，禁止LocalAccount/Account所有sign_transaction与eth_sendRawTransaction/broadcast、禁止写GAS/旧账/STOP。保R5预算+529guard native状态合法写；记录实际Request/response的安全字段与物理HTTP间隔，完整JSON/raw中不能出现keyURL/私钥。不得读取或打印production key，mock key反例验证sign/send可拦。可复用root已有lite-ua-root-stage-bo2h9hb8/dryrun-audit-runner-lite-root-r1.py为基，新OUT修改必要keyallowance(小而可审)，不改旧产物、不可重新设预算profile/清ban。若helper超小修复杂，交明确未完成root另派prep，主钱码先freeze。
交新commit/sourceSHA/143等physical行数/精确5触碰行diff/pins&baseSHA/fulltests stdout exit/新ROUND+GAS path/作者WTclean；源冻结先回SHA，测试与helper后收尾；停止相关写入。新真钱原文必须新SHA/round/GAS，旧user批准不被二级继承为新代码开批。


## 最新覆盖裁决 一级16:08
execute中acct=from_key及SIGNER_MISMATCH两行移到第二auth之后、baseline/intent前，仅移动两行，不改其它money参数。root预原文真实完整dry不带--key-file，继续denyroot key read/derive；真正key验证只能t2-c112用户授权后第一步dry带key，写进新原文。原要求root带真key的部分撤回，synthetic离线key测试仍必需。
参数keyfile非空表示提供--key-file；给了不存在路径不能以is_file跳过返回DRY_SIGN_STOP冒通过；该负例应失败/0sign/send/GAS不动。原no-key dry fixture改为keyfile=None，不允许因旧fixture违背新要求而改生产闸语义。
K1出原文门槛>=163已裁，启动142/签82/300不变。root137/300余163后，t2先带keydry16→余147，再execute前16→签时131>=82，最多发送/轮询/canonical62后余69；费用/expiry等无变。
