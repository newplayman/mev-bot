# G024BE Gnosis 冻结样本离线重算与闭环检验（最终修订）

三级实施执行器 G024BE 对 Gnosis 冻结样本执行离线重算与闭环校验，不调用外部网络/RPC，不改 M/BA/BC。
输入根 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024h/accepted-source`，单门控 SourceReader 缓存预算管理（硬预算 400 文件）。
1. 原 ledger chain 精确绑定 gnosis，保存 request_id 与 pre/complete 实际 schema，禁止跨链；请求意图保持 UNKNOWN。
2. 索引按 hash 聚合，隔离重复 response 与重启 request_id 冲突，严禁 last-write-wins；检测到冲突撤回全部关联 pair。
3. cap 为 50 尝试 candidate pairs，预算外不读取解析且在 NOT_SCANNED 中独立隔离；元数据缺失不硬编码默认值，记为 UNKNOWN。
4. canonical 校验修复双无效数值相等漏洞，严格要求非负合法整数；same-to 费用摘要引用明确标注 DERIVED_UNVERIFIED。
5. 独立从 receipt Transfer 对 tx.from/to 计算逐 token 整数 gross in/out/delta 并与公共 M 逐值交叉核验。
strict positive 门槛：receipt 成功、>=2 有效 Swap、同 actor 同 token 进出均 >0 且 delta >0、其余资产 delta=0；actor 与 asset 单列。
手续费仅基于 raw gasUsed * effectiveGasPrice (native wei)；未扫全窗与未证项目明确标为 UNKNOWN。

分母守恒：候选池 434 笔，抽测 50 笔尝试，通过 50 对（排除 0），严格正例 17 笔，输出样例 3 笔。
入口：`python3 tools/onchain_research/gen_g024be_gnosis_replay.py`，单测：`pytest tests/test_gen_g024be_gnosis_replay.py`。
外置产物输出于 `gen/g024be/repair-offline/`，首交 `out/` 与父旧 raw 保持不动；单测全程写 tmp_path。

二级第二最终验收附注：10 tests PASS；257实际输入=257SHA；3数据产物父复跑逐字节一致；50原tx/receipt/copy深等和身份逐值通过，146项actor-token整数父独立重算，确认17 observable positives（3例）。父真实wrong-chain原ledger反例全部50排除、0接受。摘要同to失败费DERIVED_UNVERIFIED；全窗失败/native/FX/net/G015证据待齐。只接受本固定50样本，通用fullblock与未来冲突/缺原件组合未证明，full economic closure NOT_TESTED；两轮有界收口，不第三审。父证据gen/g024be/parent-review2/evidence.json。
