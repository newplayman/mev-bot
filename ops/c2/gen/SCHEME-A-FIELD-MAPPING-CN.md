# Scheme A scale 字段映射约定（T307）

一级本轮裁定接受；依据 gen fix4 `0e2fcae2ca8e8950ae45a667fb2a683fa812492d`、t2 gate SHA256 `32aa1a785916fb32fb1fd08cf4d54d8a1e8c8e6eb17348408c5850a1a0379839`，不改业务码。

**约定：官方单常量重复绑定、禁作独立乘数。** Oracle 唯一 `SCALE_FACTOR()`（selector `0xce4b5bbe`）的原始正整数作为绑定标记重复写入下列六槽；六个字段不代表六个独立 decimals、缩放常量或乘除项。t2 后续若使用它做运算，须先明确修改本约定并按适用范围审查，不得沿用旧解释默默改变数学含义。

| 原始来源 | registry 绑定字段 | price evidence 对应字段 | 现消费方式 |
|---|---|---|---|
| oracle `SCALE_FACTOR()` 单返回 | `dependencies.feeds[0].scale_factor` | `feed_samples[0].scale_factor` | 正整数、对应值一致 |
| 同一单返回 | `dependencies.feeds[1].scale_factor` | `feed_samples[1].scale_factor` | 正整数、对应值一致 |
| 同一单返回 | `dependencies.feeds[2].scale_factor` | `feed_samples[2].scale_factor` | 正整数、对应值一致 |
| 同一单返回 | `dependencies.feeds[3].scale_factor` | `feed_samples[3].scale_factor` | 正整数、对应值一致 |
| 同一单返回 | `dependencies.vaults.base.scale_factor` | `vault_conversions.base.scale_factor` | 正整数、对应值一致 |
| 同一单返回 | `dependencies.vaults.quote.scale_factor` | `vault_conversions.quote.scale_factor` | 正整数、对应值一致 |

- gen 来源：`scheme_a_candidates.extract_oracle_dependencies`（官方单 scale getter，T305 三独立 raw 解码 `10^16 / 10^24 / 10^6`）。t2 gate 的检查见195/217/245/262；234 的 `price.scale == 10**36` 是价格表示精度，与各市场实际 oracle SCALE_FACTOR 不同。
- registry 完整数学价格仍由既有 RAW_LOCAL 官方整数公式重算并对 `price()` 核验；六槽绑定本身不等于 sender 独立重做该计算，不扩张既有证据能力。
- `sample` / `conversion_sample` 继续按实际 getter 证明；零 feed/vault 的常量一规则不变，不从 scale 字段推 decimals 或 vault 汇率。
- 本表不更改 epoch、3块/6秒/30秒、新鲜度、身份、STOP、预算或资金闸。

30批准市场的历史配置边界：11 个市场仅一个 distinct aggregator，须补当前同B日志/round/仓位/epoch/unsigned 等全证后再判；19 个多 distinct aggregator 市场缺其他 feed round 时维持 UNKNOWN。当前30/30准入仍UNKNOWN，不因本约定成立放行。

原证与复核入口：`REPORT-T305.md`；原件目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t305-root-semantic-6d39d_ci`。
