[NEED-APPROVAL] 仅供一级审阅的用户 t2-liq 一次性 SMOKE 窄修授权草稿；以下引文不是用户已说的话，未向 t2 发指令。

用户可贴原文：

同意在 t2-liq 对 RH 早退冒烟发送路径做本次一次性窄修，仅修改代码并运行离线测试。以已审 T197 目录 rh-t197-cli-trust-root-20261015T140500Z（源清单 SHA 1066ceb6494438d39da80db4f280fd9a0192908a149da2bb04e6dfbcaf975642）为基线，在新唯一目录交付，原冻结包和所有证据保留。

本次只修以下四项：
1. gas-plan 及其资格/审查绑定改钉候选源码、calldata 构造规则/模板与 gas/费用规则 SHA，不再钉逐块变化的完整 calldata SHA；保留空 legs、executeArbN selector、零 value、固定身份/目的合约、利润单位及所有安全约束。块号、时间戳、deadline、maxBlock、生成 calldata、nonce/余额/baseFee 及费用决策在同一版本签名前现取/构造/校验，逐项和 calldata SHA 写入并复核 pre-sign proof；不得跳过 BAD_LEG_COUNT 且外部 calls=0 的检查。
2. cross-sender 对账改为授权钉已审程序/规则 SHA，当前头及其 canonical hash、nonce/pending、已知交易与账本证据在签前同版本只读现取并生成 proof；资格不再钉会随每块变化的 cross-sender 结果文件 SHA。保留来源 SHA/预算计数、nonce 一致、无未决/未知/漏记等全部对账判据，缺证据一律 fail-closed，不把 UNKNOWN 记零。
3. smoke 资格必须同时核 independent_review 与 level1_review 两角色，要求真实已提交原件/派单/输出 SHA、非作者且两角色身份不同，并绑定新 smoke 候选、规则和 stage=smoke；不得挪用 CREATE stage 的旧 ACCEPT、伪造审查人、用存活 PID 或布尔标记替代来源核验。已验 trust root 908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130 不变。
4. early_smoke_entry 的真实 CLI 增加与 CREATE 相同的 --ledger/--lock 参数。readonly 允许新唯一临时路径，live 强制 /home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl 和 /home/ubuntu/ohio_research/probe-wallet.lock，live 仍须独占 wallet flock，失败即停。保留 --enable-live 与全部原有实盘入口限制；readonly 不读 key、不获取生产锁、不写生产账本。

不得改变信封范围、EOA、chainId、已部署合约/runtime、单 rh_official 路由、nonce/余额/canonical 校验、回执/确认与停止/收尾规则，不得重试或回退。全部 wei 帽不变：早退冒烟≤30000000000000，CREATE≤300000000000000，UTC日≤1000000000000000，168h信封累计≤2000000000000000，余额底线400000000000000；既有回滚熔断和 UNKNOWN 即停不变。新 bootstrap 只能由已审程序真实重建，须覆盖当前 nonce 并承接已付 CREATE gas，不重置累计、不绕过覆盖不足检查；本次不授权改账本重建程序或伪造 proof。

交付须包含新源/依赖/配置/完整清单 SHA、四项 diff、真实 stdout/stderr/exit，以及完整 smoke 协调器到非签名 signer 边界的录制回放和负例测试：跨块/跨时动态输入正常刷新、nonce/余额/canonical/费用/来源缺证仍拦截、缺任一角色被拒、readonly 与 live 锁账路径隔离。使用早退冒烟自身的真实录制输入；不能以 CREATE 的15条 raw 或 mock 资格冒充 smoke 实盘入口验收。原件未齐则列精确输入清单，不补造 PASS。

代码交付后再由二级按 CREATE 已走通流程组织一次非作者 agy high 复核、两角色新资格绑定、实际发送机同一 CLI 的 readonly 录制回放（socket 全阻断、证明资格 ACCEPT/bootstrap PASS/停签名器前/key读取0）、key 元数据只读核，再交一级终审；两命令只允许 mode 和临时→正式 ledger/lock 三项值不同，其余参数、解释器、工作目录逐字一致。测试环境的回放适配器不得带入 future live。

本次不授权真实预飞/RPC、读取真实私钥、获取生产钱包锁、写生产账本、签名/发送/部署、开 LIVE、移除 STOP 或启停服务/feed，也不向其他窗口下执行指令。只在本次四项及其同路径参数/类型传递范围内修复，遇其他资金闸问题列出交回，不自行扩大范围。

一级审阅说明（不属上方用户授权原文）：

- 来源：INBOX 2026-10-15T16:06Z；根反例 ROOT-T211。钱代码仅由用户本人在 t2 授权后修改，本线未动。
- 新 bootstrap 按一级裁，10/16T00:00Z 后由已验 collect_bootstrap_inputs.py 采；家庭执行 head 必须已覆盖 CREATE 块 89,340,107（该笔 tx nonce318，完成后账户 nonce319）。这里“覆盖nonce319”指当前账户nonce覆盖，不是等待尚未发送的nonce319冒烟交易。
- 采集器：codex-t2/c2liq/t1-bootstrap-collector-20261015T115756Z/collect_bootstrap_inputs.py；程序/来源另按一级既有授权，不纳入上方只改码+测试范围。若家庭节点仍落后则报一级另定来源，不自动切第三方。
- 原 R2 窗口至2026-10-21T19:38:20Z、已付 CREATE 70145101650000 wei计入累计；新UTC日按真实账本日界核算，不清零信封累计。
- 尚无新 smoke 真实录制与 qualification ACCEPT；此稿只解决代码授权，后续只读材料、独审、同CLI验收和真实早退发送仍分别取证/放行。
