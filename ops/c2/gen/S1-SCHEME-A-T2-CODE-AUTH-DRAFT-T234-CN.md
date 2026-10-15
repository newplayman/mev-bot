# T234：用户在t2-c112贴的(a)写码原文草案（一级终审前不使用）

只在用户本人选择后由其亲贴t2-c112；一级/二级转发本文件不是t2当轮授权，不下任何启用/开批指令。

> 我本人授权你在Base chain8453项目**只写(a)接入代码和指定离线测试**，基线d2b8d96f3344830e07721962cd1603f4a4e2c325（sender.py SHA f6cd2af077674dbe5fe6d2a7b1966130e42fff185570a3ad325ee4e6a5316011，fresh gate SHA aacd6698a62d240baa447f417a3b84902e266e93824c48e06ecbd56636a5f41b）；S0 continuous另以T225只读快照包中记录的生产SHA780b93a5054089be2f3cde076be7e1342fdd3d62ce71925a72701ebad82b133a核对。只改`tools/base_liq/sender/observer_fresh_gate.py`、`tools/base_liq/sender/sender.py`、`tools/base_liq/research/s0_continuous.py`及新`tools/base_liq/sender/test_scheme_a_trigger.py`、新`tools/base_liq/research/test_s0_closed_state.py`与原test_scheme_c_t220.py/test_sender.py指定相关测试（不全仓发现）；以`ops/c2/gen/SCHEME-A-SCOPE-T234-CN.md`第3/4/6/7节证据契约为界，业务预计160–280增改行，不改其它职责。
>
> 新scheme_a_v1按触发类型严格验证：Morpho类保持T227固定地址/ABI/market/borrower主体规则；oracle类仅接已证明该市场依赖的聚合器AnswerUpdated，borrower由同市场真实快照/HF证据绑定，不能要求oracle事件含borrower，也不能把地址白名单改成任意合约。四feed/vault/sample/scale/registry依赖未知或配置切换无证即拒，监控241不等于执行241，不增加既有代币/市场准入豁免。rawB/hash与独立header(B)/parent、最终MC3祖先同核；报价/健康H独立，支持H=B或B+1，B+2拒；不覆盖B/H或刷新旧时间。0<N−B≤3、0<N−H≤3、0≤N−C≤3和原6s/30s、mono RTT/墙钟/deadline/STOP/codehash/GPO/L1 fee等闸全保，严格MC3返回数组/slot数量，不做Optional跳过。
>
> S0 closed_state仅适配真实已封H机会的引用资格/行字段，并用原sign_event函数产生同H/market/borrower/unsigned tx的真实研究引用：保留原研究模式，记录真正observed frame及B/H/证据指纹，不伪造同帧排名/delta，不复制旧引用、不以无签名占位行通过引用闸。签名函数本身、生产key文件/账户/nonce算法及钱包不改；实际签名/读取生产key不在本授权内。若无改matcher的同等方案已能实际接通，可用证据替代该改动，不为了凑范围修改。
>
> 不改变任何真实交易金额/route/calldata构造规则、minProfit/40%出价/P7日20+30=50/累计净亏/余额/连续回滚/UNKNOWN熔断，保留F-R1/F-R2与既有LIVE信封。未知就拒；不要清除STOP、旧UNKNOWN、熔断、intent或R5预算/任何费用账。用新worktree和新唯一产物目录，不删除/覆盖重建旧文件，不用TemporaryDirectory/TempDir自动清理，使用外置盘mkdtemp只建不删。
>
> 测试固定名单运行（禁止全仓unittest discovery），网络默认封死，只用保留的真实录制raw/本地合成状态与反例；合成密钥只可用于纯本地/无fork测试，不访问生产钱包key/不向任何外网发送交易。重点覆盖raw身份、错误feed/market/borrower/vault、B/H分离、3→4块/6s/30s、原子slot/STOP/坏账与closed_state引用，拒例生产sign/send计数0。保留基线既有1fail/1err对照，不能称112全绿或删测试求绿。提交新commit/每文件SHA/diff/实际测试名与stdout/未决项，交一级和二级复核；agy复核由二级另派high。
>
> 本条只授权写码/离线测试，不授权任何真实RPC、key读取、生产签名/广播/资金操作、服务启停、LIVE启用、paid试跑或新feed连接。真实只读预飞须另按我已批准的总范围验证条款/预算核对后执行，不能由本条推导无限或已获运行资格。未经本人批准扩大文件/签名/资金范围就停在可审查产物并报告。

总范围文本中的一次免费只读验证如被用户批准，届时t2仍须核自己的当轮原话与预算；当前不执行。首次先码+离线，以便一次交出具体冻结stage/命令/总请求上界再做真实只读验证。
