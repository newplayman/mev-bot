# G024BC 冻结高候选重算

仅离线重算指定 Berachain 与 PulseChain 冻结件，不采集新链数据、不改 M/BB/BA。
输入严格限制于 `gen/g024b/berachain`、`gen/g024ab/pulsechain` 与 PulseChain ledger；AU/AV/BA 仅提供已验 provenance 规则。

脚本最多处理每链 50 对、总计 100 对、400 个实际输入文件；ledger、原始 body、冻结副本和候选件均走同一缓存读取门，唯一实际读取数与 SHA 写入外置 `gen/g024bc/repair-offline`，保留既有 `out`。
PulseChain 必须由原 getByHash 与 receipt 独立 body、ledger SHA、唯一原始记录及相同 block/hash/index 绑定；逐行保留 request 状态、HTTP/RPC 错误和 method/namespace，缺 request ID 或 intent 时保持 UNKNOWN。
缺少原件的候选标为 UNKNOWN；Berachain 聚合 receipts 没有独立 raw provenance，不能作为真实 fixture。

Sync 是信息事件，不计入 Swap/flow。严格 observable positive 要求至少两个严格 Swap、M 与 BA 独立 actor 整数账一致，且同 actor/token 正净增、其他 token delta 为零。actor 字段取原 tx 的 from/to 地址；cycle asset token 单独报告。总 positive 数与最多三条 examples 分开。
失败费仅按 `gasUsed * effectiveGasPrice` 计算；缺字段为 UNKNOWN。同 to 覆盖只报告 SAMPLE_ONLY。
原 block timestamp 缺失时窗口时间为 UNKNOWN。池/机器人身份、native/internal trace、FX 与 full net cost 未闭合，因此真实 full economics 为 NOT_TESTED。

复跑：`python3 tools/onchain_research/gen_g024bc_frozen_replay.py`
回归：`python3 -m pytest -q tests/test_gen_g024bc_frozen_replay.py`

父第二最终有界接受：7tests/243实际reads=243inputSHA/4数据产物复跑一致/98原body深等/10正例整数抽测。49Pulse样本、10positive与3example分开；Bera独立pair缺证UNKNOWN，非路线零。三级曾覆盖首交派生out，父parent-review1/replay保留首验副本；当前修订以repair-offline为准。已知request intent仍UNKNOWN，不扩大为独立请求/经济闭合证明；未触达HTTP/RPC混合错误body门控未验证。
