# T271 晨间一次性合并原文的定稿约束

状态：待T270/PID52659非材料作者high结论；本页是起草约束，不是用户授权原文，不交用户贴入，不授权改码或发送。
来源：本c2会话一级对T269/270裁定。T211“遇其他资金闸列出交回”仍约束当前执行；L1>0、NI/头baseFee相等不在既授权四项内，现不改。

交付必须只有一份可贴正文，由c2起草、一级逐SHA终审；待52659审后填写具体最窄修点、基线和绑定，不写宽泛“其他同类顺便修”。

1. 授权范围一：在T238权威候选增量修gas两闸及审查认定必需的gas关系输入，限定具体函数/字段与必要配置pin/manifest、离线测试。所有nonce/余额/canonical、STOP、wallet独占、单rh_official、wei帽/停止/收尾不变；不扩大到账本程序/F3/Rust或其他路线。具体“零L1已知值”和NI估计baseFee的规则须由非作者证据支持后定稿，不先把当前闸换成无条件通过。
2. 授权范围二：修后自闸全部齐即由用户t2窗口执行1笔早退smoke，gas最坏费用≤30000000000000wei，value=0，固定EOA/合约/runtime，预期BAD_LEG_COUNT且外部calls=0。任一闸不通过/UNKNOWN即0发送，不重试、不换路由、不跳nonce，不催t2执行。
3. 自闸：非作者high ACCEPT（覆盖实际新源码/规则/三材料）→全18键independent_review+level1_review真实双角色资格（已提交/派单/输出SHA，distinct身份、trust root不变）→实盘机future-live同CLI readonly PASS并证明key读取0/0签发→key元数据只读（存在/普通文件/非symlink/0600/属主/64–67字节，不读内容）→一级终审。每项须有同最终SHA原件；全部缺一不可。用户本人贴前不改码；贴后若代码最终SHA与预填不同，按这一窄修授权自闸留痕，不虚构预知新SHA。
4. “同CLI”新增--out第4项差异是本次需用户明确批准的范围变化：仅--mode/--out/--ledger/--lock四项值可异；其余argv/解释器/CWD逐字相同，qualification/gas/asset/deployment/cross五输入SHA同。两out各新唯一不复用，不删原件。正文最终须并列完整readonly/live命令，逐项指出四差异，不留日期宏/省略号/占位符；新增环境/adapter不得混入live。
5. 显式风险与边界：F3 native_ledger_rebuild仍48次硬拒，需重建超帽时停，另授权才改；arb无固定单笔帽，单笔可达日帽1000000000000000wei（本次不额外授权arb运行）；日帽1e15/168h2e15/余额底线4e14不变，既付CREATE70145101650000wei承接累计、不重置。早退≤3e13，CREATE≤3e14（已完成不再授权部署）。
6. 原R2窗口精确至2026-10-21T19:38:20Z（一级本条简称10/21 19:38Z），不重置168h或延长窗口。未知/签发拒绝/回执超时停止并只读对账；15确认、code/owner/PM/nonce+1/余额差gasUsed×effectiveGasPrice及账本/资产收尾复核按原冻结规则。

当前基线：candidate manifest6462c8078f7eb1c8b2af2d297ffbbf85d31cebe18458bbbc431ab4730fa40788；early_smoke639e8a69a88d790d60d3bbf64c33fb50f9e24afb8e0b5c235b24c3c98ac5cbef；native_weiec0864d7da9932dd7d02539259daafbc45b7ac4acac647e133732894021fb0b2；runtimeadc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4；trust root908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130。

原T211可贴正文SHA817342a6a778c313a548013f95375db0e8d31509492e6bfffdc6c095c3403344；其末节明示本次不授权真实预飞/key/钱包锁/签发，并遇其他资金闸交回；旧文不修改。本次尚无新的用户授权。
