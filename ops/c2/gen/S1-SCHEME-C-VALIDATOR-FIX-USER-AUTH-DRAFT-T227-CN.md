# T227：供用户在t2-c112贴出的validator窄修授权草案

状态：DRAFT，交一级审。本文件、二级通知与一级转述均不替代用户本人在t2-c112贴出的原话；本线不发写码或启用指令。证据桥T226单独审批，不含在本草案。

> 我本人授权t2-c112以commit 553cb7462ef5591723b13acea6da9689c6829c4f为基线，仅修方案C候选validator的原始日志身份核验与对应离线测试。只写码和离线测试，不读取钱包私钥、不签名、不广播、不运行observer或sender、不做RPC、不启用LIVE、不改STOP/账本，不涉及T226证据桥或S0生产改动。
>
> 基线sender.py SHA256 f6cd2af077674dbe5fe6d2a7b1966130e42fff185570a3ad325ee4e6a5316011；observer_fresh_gate.py SHA256 2d82241c643068d6888e535f1cbaf062688f2113269928c43d8e9a72839043d4。先核版本，旧源码与失败测试原件保留，不删、不覆盖重建、不改他人分支。
>
> 产品码只改observer_fresh_gate.py::check_scheme_c_candidate所需的raw log地址/事件/主体校验及固定ABI映射。日志address必须等于已批准Morpho Blue地址0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb；topic0必须是已有批准范围的Borrow、WithdrawCollateral、Repay、SupplyCollateral、Liquidate之一；topics数量/每项32字节编码及地址topic的高12字节零填充须按这些事件ABI校验。market由topics[1]核对到待清算market_id；Borrow/WithdrawCollateral的onBehalf取topics[2]，Repay/SupplyCollateral/Liquidate的主体取topics[3]，核对到待清算borrower。不能统一取topic3，不能把receiver或额外注入的log.market_id/log.borrower当作原始身份凭证；现有外层与decoded字段校验也不得绕过。
>
> 保留并使用原版本的block/hash/tx/log_index绑定、非零hash、来源审计/canonical/年龄检查及UNKNOWN拒签。AccrueInterest没有borrower，本轮不新增事件类型或豁免。不加任何RPC，不以额外receipt查询代替本地ABI核验。
>
> 必须使T225五个固定反例全部从accepted翻转为FreshnessError拒绝：foreign_contract、unsupported_topic、foreign_raw_market、foreign_raw_borrower、missing_identity_topics。原反例输入与输出在onchain-research-data/gen/c2/c112/scheme-c-sender-t225-input-90h0rewm/ROOT-PURE-VALIDATOR-COUNTERS.json；相同冻结输入不得被改成别的反例来报过测。另保留合法事件正例，特别是Borrow/WithdrawCollateral中onBehalf与receiver不同仍按topic2正确绑定；receiver冒充borrower应拒。topic3类正例及错误填充/缺失/多余topics也应有可翻转断言。
>
> 测试仅改test_scheme_c_t220.py，以及test_sender.py中因严格身份校验而需纠正的候选fixture。合法fixture要用Morpho真实地址、支持事件签名、真实ABI结构的market/borrower；不能继续把任意0x44地址/单个0x55 topic当合法日志。test_sender.py中本轮合成候选的“recorded-k1”非hex身份也应仅在候选fixture中换成格式合法的合成market/borrower；不要改K1链上实录、交易、费用、账本或原断言来迎合新检查。
>
> test_scheme_c_t220.py现7处tempfile.TemporaryDirectory（基线行81/135/188/196/211/240/277）机械替换为tempfile.mkdtemp()只建不删，临时文件全部留在外置盘新路径；可以复用现有只保留目录的测试helper，但不得通过cleanup/Drop/__del__间接删除。禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理，禁止覆盖重建。保留原测试实质证据，换安全目录后复跑。
>
> sender.py与其他产品模块不改，原3块/6秒/30秒、STOP/monotonic deadline、MC3原五槽及6/7槽追加规则、codehash、GPO/费用/预算帽、资金与交易参数不动。若确需扩大产品文件范围，先交具体diff与原因报一级，不顺改。
>
> 所有离线执行禁止网络、密钥、实际签名/广播；只跑显式指定的方案C与受影响回归模块，不做全库discovery。交新commit、各文件完整SHA、相对553cb746限定diff、五个原反例新输出、合法ABI正例和受影响回归的命令/exit/原始输出。之后一次非作者agy high差异复核；真机预飞、证据桥、任何生产启用仍待各自明确批准，不因本次代码授权自动生效。

一级审阅要点：本次实质修复为raw log身份绑定；临时目录替换是机械残余，二者不应混作“全部代码重做”。代码行数按实际diff报告，不凑数。T226的新gen证据输出、S0 adapter/sidecar和新报价分支均不在本授权内。
