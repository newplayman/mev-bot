[ESCALATE] T220 — 用户方案C设计/成本/范围已交非作者high附条件接受；审批包就绪，0RPC未实施

- 用户14:47三点已落：observer去逐块public header、保格式/冲突/缓存/3行HB checkpoint，观测UNVERIFIED但cursor推进；sender只在候选签前核header hash/祖先parent；原3/6/30/预算/身份/STOP不放宽。已用git show核冻结ff7810b5/source caeb，避免主树旧sender误作基准。
- B/H/C/N区分：候选B与健康H可不同；独立header(B)有合格来源/新鲜度时复用已有H，否则1次独立public读。原子5项增至6/7，同次MC3核header.hash==observer.logHash==blockhash(B)，parent==blockhash(B−1)，0<N−B≤3；原H/C/keccak/严格ABI/fee/mono/deadline/STOP全保。缺证据必拒，不改Optional跳过，不把单候选核验宣传全历史VERIFIED。
- 成本：observer稳态public0/h有4明确条件，controller每轮head≤22/名义120h；sender每候选新增0–1 free HTTP、paid0、外层MC3不增。paid正常H21600/G21600/MC343249=1728980CU/$0.518694日，距日帽171020CU/$0.051306；月10与余额2不涨，当前最后估算至floor约15.416满日，不承诺全月24h。新payload时延/full_submit上界/候选覆盖率UNKNOWN。
- 范围：只gen一个冻结observer模块约15–40增删，另4字节同；sender.py约50–110、可选pure fresh_gate0–25、metadata5–15、指定测试100–200。估算非硬承诺；S0/U26D/钱包/合约/费用模块不动。sender后续须本人t2原话/codex，本轮未派钱码。
- 作者high88919实交4件，root纠正其仅Liquidate候选/原业务4字节零改/缺证据可跳/未赋值header/仍5项decoder/100ms/IP独立等草稿错误；修订设计3件后独审，原稿留证。
- 非作者high首93888仅读无交付拒，第二最后97860/守护97859于15:08:04真实exit0/SUCCESS、117.54s，书面ACCEPT_DESIGN_WITH_PREREQUISITES齐；root核3实际raw(229/4580CU、public+138、406.317142s/游标181)和16个模型/槽数比较均过。未第三轮。原件DATA/scheme-c-independent-r2-capsule-ll9t3qqq/{RAW-STRUCTURED-REVIEW.json,REVIEW.md,ROOT-ACCEPTANCE-T220.json}。
- root不采三处判词：final HB head_age29.581在停机后，不能据其说是失败瞬间停因；未测候选数不当0/DEGENERATE；IP/ASN不同不是物理独立证明，也不新增IP/ASN硬门槛。保可审计跨provider family/无同源回退、物理共享UNKNOWN。书面设计附条件接受，非实现版B/code/preflight资格。
- 必须先补当前候选schema/hash来源盘点（尤其oracle-only无日志块缺hash则拒，覆盖UNKNOWN），引用旧合约不变量原件；批准实现后仍须新SHA非作者B代码审+真机真实public全路径(付费/签发stub)+用户新批。当前0新生产RPC、未SSH/读key、未动生产/资金、全部worker退出。旧observer仍停/0953批准已用尽。

交一级报用户：SCHEME-C-APPROVAL-PACKET-T220-CN.md + SCHEME-C-DESIGN-APPROVAL-MANIFEST-T220.json；设计SHA33f0b305ab62e2394a4a6c4170b0c4ad7241a4d1aeda40647ccdf7ebd8ddf83c，成本afb5950c…，pseudo07337fc9…（完整见manifest）。本包只批设计/实现范围，不含部署/付费试跑/LIVE。
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
