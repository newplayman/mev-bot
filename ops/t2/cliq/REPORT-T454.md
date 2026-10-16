[ESCALATE] T454 calldata桥R2仅收离线组件：真实0/2 BOUND，缺4个中间腿minOut，暂不能喂POSTHOC70%或live sender。

- agy2 high第二次actual49143实际交代码(非计划)，原8产物SHA根核全同，禁删扫描0，根阻网6tests全PASS。bridge.py d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9；接口712f7eb9。合成正例不算真实覆盖。
- 两条真实输出都是UNKNOWN且final_calldata_hex=null：N89990566四腿缺leg0/1/2 minOut；N89991226两腿缺leg0 minOut。最终腿out来自完整event，其他固定编码字段已按源码提取；journal实际无legs，已联合nodestate完整event，未猜字段/未碰hash。
- 原Rust leg_specs用每腿prefix quote outs按10bps折让；这些中间输出不在当前影子公开记录，所以只靠legs/amount_in/final_out无法唯一还原。最小补证是对应4个prefix_out或minOut，或者用同冻结报价器在该N池状态重算(这会引入新只读采集任务)；是否允许影子后续补记unsigned calldata/4中间字段、或离线历史重算交T1J裁，C2不改/重启v31d，不开feed。
- R2此次缺真实绑定是数据/规格依赖，不因0/2自动升档重写；桥有实现/根6测过但真实性准入未过。任一未来记录只有SHA/bytes100%才BOUND；原门槛100%不放宽。真实POSTHOC成功率仍UNKNOWN。
- 集成提醒：sitecustomize.py是审计阻网测试夹具，不能随桥作为生产全局启动hook；bridge.py会尝试import sitecustomize，生产打包须隔离测试hook或审其影响，避免把网络永久拦到提交器。当前0生产部署。
- T447作者收到透明控制通知：真实R2在新ROOT，pending4minOut，不把接口存在当实证通过。R3可收rebase/接口组件，不据此生用户批量授权。
- 原件ops/c2/liq/t454-calldata-bridge-r2-intake-20261016T102841Z；0新RPC/0生产key/0签发/0写钱账。SMOKE T45260913仍同UUID补审af881，18双角色待审。
