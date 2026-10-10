[DONE] PARTIAL G024M 第二档修订结果
> 二级最终部分接受附注：只接受ERC20流水/真实Swap形状与失败执行费诊断、四链冻结回放及已核实raw映射。真实闭合fixture NOT_TESTED；WETH无Transfer时wrapped流缺失、顶层native去重未证，native/WETH账本NOT_VALIDATED不可用于净利或闭合。公共模块是诊断接口，完整闭合UNKNOWN，后续批只调用本模块，不能自行补闭合实现。父小修为observed加≥2Swap/顺序门控、wrapped事件强制UNKNOWN，无第三审。

实现提交：`2d3e42571006e140641329dbcd1760817bda226e`；离线 full-block join 补丁：`e2cff6e86f37589d3df0cc43aa57c0c20e0fb2c7`。
公共接口、语义与范围见 [G024M_CYCLE_CLOSURE_CN.md](G024M_CYCLE_CLOSURE_CN.md)；源码 SHA256 为 `21b543c8074ab118088a24dbac429540f4ae272722828fad652ed293e6ebe294`。
Swap 仅支持经过 topic/data 形状核验的 V2/V3；Sync 排除；Approval 不阻断；未知事件、pool emitter 未注册、log 顺序不全均为 UNKNOWN。
失败 receipt 与真实 tx 按 hash 配对：status 0 不记 tx.value/执行转账，actors 账本为空，实际 gas fee 单列。
WETH Deposit/Withdrawal 必须显式配置 wrapped token 地址，Transfer mint/burn 与事件逐一配对；缺 trace 的完整经济闭合不判真。
真实普通 Swap 夹具：Berachain `0x32307dcd7ae1250ef016d258693ddcff1c97416bc10bc2987e683254abe853f4`；receipt raw SHA `aa53c3c6110436b25c7bd95b75b10fa924be3650dd505aab67378a78c7f9936b`，交易所在 block raw SHA `92353de01b8315eaa640a0323b3f4ba9200fbd4ab4b19e197283c72d7e9b1dae`。
真实失败夹具：Berachain `0x6071397985bafb2222f2449731e70289a12e604c250c0f50cfd5ab05c2676e0d` 和 `0xe6d7bbc421e13c4f25396276fd456bf569d5abd48334d0d8dbc0fc40a5d86572`；receipt SHA 分别 `cbb86c2fa332856126c6860b90f9983fc60f02bd5f5a51e65104396f23367326`、`74d08207bfe2edf9d6c41b0821a571b8dee154221a6a3c147f3d592b122ded23`；交易 block SHA 同上。
两笔失败样本 gas fee 为 `34676333467633 wei`、`310731000000000 wei`；不代表全窗口费用。
冻结正式窗口逐笔重放：Arbitrum 300/575 sampled candidates、Unichain 27/27、Ink 300/303、Berachain 248/248，共 875；候选总数与 receipt 窗口分别报告。
G024B master manifest 中累计 RPC attempts `280_RECOVERED_CUMULATIVE` 是请求计数，不与 875 条 receipt 样本相加或互换。
复用 G024B/G024C 已存在 full-block raw 按 hash join；正式窗口字段完整配对数 2，其余缺 tx fields 均保留 UNKNOWN，无 RPC 补采。
四链可判定 observed-cycle 分母均为 0，率记 `null`；不能将 UNKNOWN 记为负例。当前冻结数据未找到真实完整套利闭环，真实 closure fixture 为 NOT TESTED。
新输出未覆盖旧 medium 结果：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024m/repair-high-result/`。
其中含四链 cases JSON/CSV、chain summaries、独立 supplemental failures、fixture/source SHA manifest、input/output SHA manifest 与 stdout。
`pytest.stdout` SHA256 `f82ef5dfe7698ffb764de054a81d190d7df4e7119218d436d12350d7af175f80`：`7 passed`。
`replay.stdout` SHA256 `07e0f2a58871e93a90b15760ddabcdf3071360ca650d718e32138dbf436b8626`；输入/输出 manifest SHA256 `b263a0aefd1c29daa76609b4c3bed9be2dfd704727a259737cf3e637fc12c033`。
未验证净利、窗口全费用、基础设施成本或机器人身份，结论仍为证据待齐；后续 G024 批次应调用本公共接口。
