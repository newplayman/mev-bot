# T607产物更正记录

首批写出的 review-supplement.json、review-supplement-addendum-01.json、SESSION-IDENTITY.json 尾部各有字面量 \n，因此不是可解析JSON。本轮发现后没有覆盖或删除它们；已另建对应 *-v2.json 并通过JSON解析。首版 SUPPLEMENT.md 对T560“现解码器fail-closed”作了过窄解释；已由 SUPPLEMENT-ADDENDUM-01.md 和合并报告 SUPPLEMENT-FINAL.md 更正。最终机器判定请读 review-supplement-v2.json。
