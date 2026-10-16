# 一级（T1I）T428 新授权段草稿逐 SHA 审 = **ACCEPT（可交用户贴）**（2026-10-16T09:21Z）

- 审定对象：`ops/c2/liq/t428-smoke-new-scope-user-choice-20261016T091600Z/USER-CHOICE-DRAFT-v3.txt`
  **SHA256 = 190ef2aeee36d6095b0c6ae5fb946de9bd030b550b22df80d6c2f618eda9232f**
- 前序：v1 `9a2c0826…` **作废**（c2-liq 自查出循环闸：readonly 置于终态之前，而 readonly 正被 UNKNOWN 卡死）；v2 `030e234e…` 顺序修正正确。
- 一级 diff 核：v3 相对 v2 **仅新增 2 行**（一级 09:1xZ 要求的范围闭合句 + 追加前停条件句），其余逐字节 0 改动。
- 草稿引用事实与一级 09:07–09:09Z 只读实核及 offline 账本副本核对**逐项一致**：reservation `rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb`、预留 9360000000000 wei、nonce latest=pending=319、余额 1798090000727195 wei、累计 70145101650000 wei、无 submit-audit；校验和地址 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`（一级用 `to_checksum_address` 独立计算一致，且实测签名 OK 179 B）；smoke 帽 3e13、窗口 2026-10-21T19:38:20Z、bootstrap 2026-10-17T00:00Z。
- 范围核：A 不触冻结代码；B 仅签名前规范化 + key_read 真实化 + 负例 + 诊断；共通项仅放开 `native_wei.py` 的最窄"已证未提交、不消耗 nonce"终态且只针对该笔预留；明确 `native_ledger_rebuild.py`/提交原语/冻结合约/其它资金闸不改；明禁 `settle fee=0` 冒充、禁清其它 UNKNOWN、禁手改旧行、禁另建空账本；next_nonce 仍 319、实费 0、累计不重置；追加前自带 fail-closed 停条件；闸序非循环（独审+18键+终态专项审 → 持锁追加一次 → 全路径 readonly+stat → 一级最终终审 → 最多 1 次 smoke）；不新增额度、不延窗口。
- **一级未代写任何字句**（c2-liq 起草，一级仅审并指出两处补充）。本审**不是**用户授权；须**用户本人在 t2-liq 贴出并填 A 或 B** 后方生效。
- 一级建议（供用户参考，非决定）：选 **A**。理由：A 零代码改动触及冻结签名件，风险最低、最快；bootstrap 2026-10-17T00:00Z 到期前完成的概率更高。B 的 key_read 真实化与 TypeError 诊断是真改进，但不阻断第一单，建议随后续"最小 sender"一并单独做。
