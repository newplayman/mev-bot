# T613 分类补审

范围判定：UNKNOWN。本件只对 T598/T607 既有结论分级；完整代码结论仍为 UNKNOWN，生产可达性仍为 REJECT。不替一级出最终 A 或 FINAL-BINDINGS。

## F001：成立；影响边界
判定：UNKNOWN。T598 记录 status=0 rollback 被 batch 顶层输出改成 settled；nested settlement 与 ledger 仍保留 status=0。顶层分类错误成立，直接资金闸绕过证据为 UNKNOWN。不把输出标签错误扩大为账本已结算或资金已放行。坐标：T598 REPORT.md:41；review.json /findings/0。

## F002：入口证据缺口；不要求每批自动初始化
判定：LIMITED。R7 USER-AUTH-FINAL.txt:7 授权持生产钱包锁创建一次 genesis。候选 initialize 要求持锁、源状态终态、审批与 native SHA 绑定，并用 O_EXCL；正式 batch CLI 没有 bootstrap 参数，_verify_extension 只 load。缺 ledger 应 fail-closed，不自动创建。

T598 的有效缺口是没有已审的一次性 bootstrap 命令及其完整 readonly 闭环证据，不是每次 batch 必须创建 genesis。当前材料没有精确可执行命令，不能声称正式生产入口已达成。最小提案仅供一级决定：独立、一次、经审的 bootstrap 动作记录精确命令和输入 SHA，再接正式 CLI readonly 全路径核验；本次未运行。坐标：T598 REPORT.md:42；review.json /findings/1；arb_runtime_adapter.py:806-853,1644-1656；r7_batch.py:401-414,443-477。

## F003：事实确认；保证范围交一级裁定
判定：UNKNOWN。R7 USER-AUTH-FINAL.txt:18 限制 key 只经审路径；T598 审查指令 §4 要求报告 A 类 key 生命周期事实并禁止 raw signed tx 落盘或日志。它要求如实检查，不代表授权文本保证 Python 能物理清零。

源码检查 metadata/SHA/address 后由 Account.from_key 派生 Account 并保存在 signer；文件描述符在 finally 关闭。raw bytes/text/Account 及密码库内部缓冲区无可证明的物理擦除。ledger 记录 raw tx 的 SHA 与长度，原 bytes 在内存传给 submitter；现有报告无真实 key 或签名泄露证据。

可保证的最小生命周期边界：沿用冻结原语，门与 reserve 之后才实例化 signer，限制引用在当前发送调用范围，不序列化或记录签名正文；不得把 del 说成零化。是否要求更强内存保证由一级裁定。本次不改原语、不重构、不改源码。坐标：T598 REPORT.md:43；review.json /findings/2；USER-AUTH-FINAL.txt:18；arb_runtime_adapter.py:1216-1250,2055-2105。

## T607 阻断与 V2 分层保持
F-PRODUCTION-REACHABILITY、F-REAL-RPC-METADATA、F-STATE-ANCHOR、F-JOURNAL-START 均保持 REJECT；真实税资格与生产消费接口仍阻断。source143 trace 未执行，真实返回和税归因仍 UNKNOWN/NOT_READY；合成 143 PASS 不提升生产可达性。

V2：通用 ABI decoder 接受 venue 2/3；正式 source route 与 sender runtime 拒绝 V2；组合路径满足发送前拒绝政策。不能写成独立 decoder 已拒 V2。原授权是否要求 parser 函数本身拒绝仍为 UNKNOWN_PENDING_T1K_INTERPRETATION。坐标：T607 SUPPLEMENT-FINAL-v2.md:60-68；review-supplement-v3.json /venue_layers；T606 SHA 3d9b73c91d52c8f39a193179efae7cd5c9d8c518f1b1d62d81bacc83e76df179。

未决：bootstrap 精确命令和真实 readonly 全路径验证；F003 内存保证由一级裁定；四个 T607 生产阻断、真实 trace/tax scope、V2 parser 文字解释；最终 A。

本补审未重跑 suite、未发 RPC/SSH、未触及真实 key、未执行签发或生产动作、未改源码或 pins、未委派。旧 T598/T607 文件哈希匹配且未写。
