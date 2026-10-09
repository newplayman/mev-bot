[BLOCKED] R029 阶段3候选8b5f86c6验收不通过；按一级R030 NOT_READY返修，未合入。
- 冻结clean、runner SHA d390ca3c6ea9c7d7093344c5f74c4db01789baee2244c4c7e52265ef0dcea4b0已根实核。
- 作者原69PASS stdout SHA002748bec2daa52c38b3db9a5fdbe6f7dafefdee8a350153563a9065dcf83d76已核；新增4测试只覆盖默认off/字段/BR节流/上限，非完整run。
- 根真实离线反例1：我方零值自转账seq11被pool Swap过滤，expected11/actualNone；竞争者seq12被观察。
- 根真实离线反例2：缺完整带日期账本仍达到FakeAdapter.load_signer；expectedFalse/actualTrue；没有真实key访问。
- 两反例JSON：T001/R029-PHASE3-PARENT-COUNTEREXAMPLES.json；拒收完整diff R029-PHASE3-REJECTED-FULL-DIFF.patch。
- 一级审全文T001/R028-TIER1-REVIEW_CN.md；B1–B6全部纳入新R030，含进程内calldata触发、estimate+margin、NOT_SENT、canonical位置、独立UTC账本。
- 本轮不推送/不合源码/不跑live，不借转发器“无需等一级”绕过新runner SHA审查。
- 实际验收 2026-10-09 21:09:14Z；R030已新派luna-medium 40min，阶段2与R017返工持续各自运行。
