[DONE] S0 离线签名 runner 与单测已交付；实际机会输入和新机运行由 c2 负责

## 交付
- `tools/base_liq/research/s0_shadow_sign.py`：仅接受 Base chain_id 8453，value 固定为 0；从指定 key 文件运行时读取且要求权限 0600。签名原文仅驻留内存，输出 signer 地址、tx hash、签名耗时、有效 priority fee 和按候选 flashblock fee 列表计算的预测位置；无 RPC/WebSocket/广播接口。
- `tools/base_liq/research/run_s0.sh` 缺省引用 `$HOME/base/secrets/probe_key`，输入 `$HOME/base/c112/s0/candidates.jsonl`，输出签名摘要至 `$HOME/base/c112/s0/signed.jsonl`。
- 每事件字段和反事实位置口径见 `tools/base_liq/research/README_CN.md`。真实赢家 hash/index 可选输入作逐对对照；candidate fee 列表和机会事件由 c2 采集提供。

## 本机验证
- 7/7 离线单测 PASS；S0 覆盖 mock key 签名、0600 权限、chain_id 锁、fee-rank、输出不含 signed raw transaction。
- 编译和 runner shell 语法检查 PASS。
- 未读取真实 key、未签真实机会、未联网、未 SSH、未广播。7 天或至少 30 事件运行与实际逐对结果由 c2 在新机完成。

## 口径限制
- `predicted_position_zero_based` 是在输入的候选子块费用清单中按费用降序插入的反事实位置；需 c2 将实测候选队列和赢家 index 对齐，不能单独当作真实 inclusion 证据。
