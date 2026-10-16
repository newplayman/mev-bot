[DONE] T443 | 独审完成；整体结论 REJECT

时间：2026-10-16 10:14Z。独立非作者；model gpt-6-luna / xhigh；session UUID UNKNOWN，dispatch OS PID UNKNOWN；未使用作者身份。
结论分开：A 地址材料转换 ACCEPT；frozen-91 测试 ACCEPT；native_wei 未提交终态 REJECT；生产追加资格 BLOCKED。
A 材料：旧 T412 deployment 字节与 original copy 同为 SHA 6390cbb8…；新材料 SHA 4845e132…，只改 contract_address，数值相同、7 个字节位置大小写不同。18 键绑定按 candidate main 算法重算并逐键列源及 SHA。
致命反例：普通 append() 接受目标 reservation 的 settle(actual_fee_wei=0)；仅用任意 held=True 对象即可追加，重放后 next_nonce=320、UNKNOWN 仍在。授权要求 nonce 保持 319，故 native 范围拒绝。证据见 [native_wei.py](/Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-20261016T100105Z/retained-review-run-a3ulkou4/candidate/native_wei.py:274) 与 NEGATIVE-SETTLE-BYPASS.json。
定向 6/6、全量 118/118、exit 0；全量原始 stdout/stderr/exit 保留。首次全量副本漏拷历史只读 fixture 导致 15 个装载错误，已用第二个全新副本补齐并重跑通过；首次日志也保留。测试用保留式 mkdtemp 与网络封锁 shim，未触发外连。
freeze 变化：审阅副本 SHA 48777478… / 91 项与用户给定一致；审阅期间 live 路径新增 append_not_submitted_once.py 和 tests/test_t436_append_entrypoint.py，后续 manifest 为 93 项、SHA e184cc5a…（10:12:26Z）。新入口 SHA aee69098…，静态读取未执行；它不属于 frozen-91，需单独冻结复审。权威 MANIFEST-CHECK / SOURCE-DIFF 在 FROZEN-91-VERIFIED/。
基线限制：frozen candidate 声明 T361 manifest SHA 6462c807…，当前指定 T361 文件 SHA 为 4c2b5755…；逐文件按当前目录对比已完成，但原基线 provenance UNKNOWN。C2 后续须补真实 Git provenance。
T1J：a) native 代码不验 snapshot_utc；09:09:39Z 旧夹具被离线测试接受，生产不可复用。runbook 必须先持生产锁，再取同轮快照，并记录 snapshot_utc、latest/pending、前后余额、submit-audit/on-chain trace 状态及证据路径/SHA；严格要求 319/319、1798090000727195 wei。b) _load 每次按账本记录的绝对路径重读并校验 SHA；缺失/改字节副本拒绝。代码不验 0400/0500 权限；runbook 固定账本旁证据目录，文件 0400、目录 0500，不移动不覆盖。c) 老读者会对新事件报 LEDGER_EVENT_UNKNOWN；后续 reader pin native_wei SHA 25c5a577… 或经审更新 SHA。d) frozen-91 无生产追加 command；93 项新增入口仍未审/未执行，生产追加资格 BLOCKED。
授权材料文件仍是 [A/B] 草稿占位；本轮用户消息明确选 A，足以限定本次只读审查，不构成生产追加批准。未做 RPC/HTTP/SSH、生产账本读写、生产锁、真实 key 读取/签名或广播；测试只用保存夹具、假服务和合成 key。
权威交付：review.json、EXPECTED-BINDINGS-CANDIDATE.json、negative-examples.json、FROZEN-91-VERIFIED/MANIFEST-CHECK.json、FROZEN-91-VERIFIED/SOURCE-DIFF.json、测试原始输出、EVIDENCE-SHA256.txt。根目录同名 MANIFEST-CHECK.json/SOURCE-DIFF.json 是检测到 live 93 项后的早期快照，按不覆盖规则保留；请以 FROZEN-91-VERIFIED 子目录为准。
