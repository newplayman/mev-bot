[ESCALATE] T318 gen真实接口捕获已核：纯字段适配不足，按T1I停手不扩范围

- T314作者第2轮602.52s到期，仅driver/无业务commit；原driver因ops导入缺根exit1。root只在新OUT机械补sys.path；首修又被t2 sender导入的旧research污染，证据保留；第二修显式pin当前gen模块优先/清旧research缓存。0网络/删除/密钥审计闸，实际exit0/0.31s，仅运行指定_bridge_run捕获1套真实carrier/quote/live_position，未运行广套/生产。
- 固定provider68f594e8…实双参factory；单参调用真实TypeError。真实callback载体缺closed-state六字段，position缺四字段，quote缺三字段；原样调用UNKNOWN candidate schema，浅alias后UNKNOWN market/borrower/health malformed。数字是接口字段差，不宣称各自需要独立RPC。
- 确定循环：gen loop:1014在build_closed_state_candidate之前调用provider；builder:940–990实际组装price/position/H health/quote，:992要求unsigned_tx，:1005才生成schema_version/block/health结构；provider起手已要求该closed-state，还要求seal后的fingerprints。因此不能靠造空态/dummy unsigned tx/伪造proof补齐。没改provider/消费者/s0_pipeline/paid。
- 建议A（非签名gen新范围，先交一级）：允许scheme_a_candidates.py抽出“无tx的证据组装+seal阶段”纯helper（重排复用现有校验、不改算法），gen loop≤35调用该helper后交provider，最后附tx/hash。另必须列出context_reader当前真实nonce/owner/codehash/STOP/gas ledger/head/route proof来源，现尚缺生产reader；不得声称抽helper即实时可运行。估范围helper约40–80行/loop≤35/指定反例，精确diff须实施前审。
- 备选B：t2属主另行设计接受真实pre-carrier输入的provider，须用户t2写码原文，不由gen改钱码。两方案均先保持UNKNOWN/LIVE off。请求一级裁A或B；当前≤35纯接线未达，不自行第3派。
- 原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t318-adapter-driver-root-wjl78jr0，stdout-v2/exit-v2.json；driver-v2 SHA a3e12a679af5999c47f87876b239658b19227072793f90ab7d81272048d0088e。旧T314 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t314-gen-adapter-r2-qusyfzwx。
2026-10-16T05:11:32.244567+00:00
