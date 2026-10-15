# Sender方案C独立B类复核（T225）

结论：553cb746暂不通过，唯一实质否决点是raw log主体校验缺失。0生产RPC/0签发/未改任何sender源码。

基线ff7810b5→553cb746只改允许的4文件；sender SHA f6cd2af077674dbe5fe6d2a7b1966130e42fff185570a3ad325ee4e6a5316011，fresh_gate 2d82241c643068d6888e535f1cbaf062688f2113269928c43d8e9a72839043d4。原作者5+3项桩测试输出存在，不能代替真机预飞。

## 实际反例

root直接调用冻结fresh_gate纯函数，结构正常Morpho Repay基线accepted；只变原始log的5种数据（合约换成0x44…、未知topic0、topics[1]换市场、topics[3]换borrower、只剩topic0）全部accepted，5/5异常没有拒。candidate外层和log额外decoded market/borrower仍保持一致，证明现校验只信可自填的属性，没有从真实address/topic重新建立对象身份。

非作者agy high42274实际126.27s、书面REJECT；root对六条输出重核6/6。原件DATA/scheme-c-sender-t225-input-90h0rewm/ROOT-PURE-VALIDATOR-COUNTERS.json，独审与root纠偏DATA/scheme-c-sender-t225-independent-nw7lifoc。固定反例集不是全网交易错误率；独立header/MC3证明块祖先不等于证明这个log属于该市场/借款人。

## 窄修建议（仅交一级/后由t2执行）

- check_scheme_c_candidate复用已批准Morpho地址/5类有主体事件常量，address必须等于Morpho Blue，topic0必须是受支持类型，topics[1]等于market；borrower按真实ABI：Borrow/WithdrawCollateral取topic2，Repay/SupplyCollateral/Liquidate取topic3。不得统一topic3；地址topic按32字节零填充/非零20字节校验，缺失/异型拒。AccrueInterest没有borrower，不能借壳。
- 正例fixture必须是真实结构的Morpho raw log。当前test fixture用任意0x44地址、单个0x55 topic也判“valid”，需修成真实ABI，补上述五反例+两种owner索引/receiver不同反例，全部应翻转拒；0新增RPC，不能拿receipt额外查询代替local结构绑定。
- 不改3/6/30、STOP、MC3原5槽/6或7追加方式、runtime codehash、GPO/预算帽、交易参数；source_audit由后续真实桥生成，不以自填字符串当provider物理独立证明。
- 新测试7处TemporaryDirectory在最终源码81/135/188/196/211/240/277行，机械换mkdtemp只建不删后复跑即可；不因此抹掉原有实质测试证据。root未运行自动清理测试，也未改t2文件。

保留项：MC3原5槽、候选hash/parent祖先、0<N-H≤3与0<N-B≤3、年龄≤6/HB≤30、签前STOP和deadline从静态diff及作者原输出未见放宽。全_submit_fast的dry/send测试主要是源码位置检查；真实动态路径尚未通过，不称B运行资格。
