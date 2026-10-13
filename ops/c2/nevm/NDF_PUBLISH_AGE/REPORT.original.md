[DONE] ND-F 发表年龄离线诊断完成；正样本发表时不新鲜
核验时间：2026-10-13T14:28:00Z；agy medium自主§6离线短单；exit0。
- 输入固定：seg1(37860632B,9e0643f5…), seg2 prefix(17388104B,55789675…)。
- 截止as-of 2026-10-13T13:44:20.011235Z；只处理2026-10-13；总记录3649行。
- 基础分母对齐：error 7, dup 0, measured 3642, valid numeric markets 3642。
- prequote新鲜度完全对齐旧指标：fresh 3637 (99.86%), stale 5 (0.14%)。
- 既有阈值来源：CONFIG_F2.json quote_stale_ms=2000（仅作离线诊断参照，非alpha）。
- capture age (Core到DEX报价)：fresh 548 (15.05%), stale 3094 (84.95%)。
- record-publish age (Core到落盘)：fresh 548 (15.05%), stale 3094 (84.95%)。
- 分布(ms) min/med/p95/max：prequote [-164.4, 495.2, 794.7, 2776.8]。
- capture age分布(ms)：[1444.8, 5118.4, 16743.0, 83222.8]；最旧达83.2s。
- publish age分布(ms)：[1445.0, 5118.6, 16743.3, 83222.9]；最旧达83.2s。
- 最旧3例：#1 blk48416156(83.223s), #2 blk48414508(82.795s), #3 blk48435936(80.733s)。
- 目标正样本blk48435936：capture-age 80.730307s，record-publish age 80.732692s。
- 目标块延时：row.block_timestamp_utc到row.utc时延 82.079692s。
- 每轮net正样本(net>0)：prequote-fresh-positive 1，capture-fresh-positive 0。
- record-publish-fresh-positive 0；原名义测量+19.41368bps发表时不新鲜。
- 解释：仅证明发表时信息严重陈旧(>80s)，不当可成交/利润、因果证伪或关停依据。
- wire-pinning与raw payload pin保持UNKNOWN原结论不变；不改在跑采集器。
- 七天收样继续，至10/19统一评估；无新增RPC/HTTP/SSH，内存<300MB。
