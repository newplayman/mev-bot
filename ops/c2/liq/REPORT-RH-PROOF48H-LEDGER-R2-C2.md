[DONE] 第二轮部分接受：离线台账与报价源 A/B 基础工具，经二级≤30行代码小修与24项复跑；实际成交/捕获率/节点优势 UNKNOWN。

实际交付commit=663d4867（三级报告误写eb495ade，不以报告字符串代替git）；主干保留独立WT未部署。二级小修commit=ead752c2，源码已有真实更改，不第三轮派返修。
原始证据：codex-t2/c2liq/rh-proof48h-ledger-r2-20261014/{c2-tests.log,c2-counterexamples.json,c2-tests-after-smallfix.log,c2-smallfix-assertions.json}。
原24tests PASS，但root反例证明缺全部token/native腿仍计certified_fills=1；报价同高度不同hash/不同借款币仍VALID。因此原稿“全部完备”不接受。
小修：缺腿利润None/UNKNOWN而非0；phase缺失UNKNOWN；A/B要求同目标块、同hash、同借款币；坏/无偏移UTC不默选0点node，带偏移按UTC小时选。补完整合成夹具腿与共同hash，不填任何真实链数据未知腿。missing-proof旧测试期待0改为None；其余24tests全保留PASS。6个独立反例（腿、hash、币种、坏UTC、phase、错target）实测拒。
可接受：负净保留、Decimal事件价换单位、pending/unpriced使整日UNKNOWN、duplicate不假称reorg、收据日分区、跨host monotonic禁止及基本quote同机会配对。CLI quote默认、旧feed仅历史，不启动线上切换。
未接受边界：canonical回执/资产完整性仍依输入证据，实际RPC ingestion未接；旧feed UTC校准分支只把offset当delay、same session不等于boot证明，不能用来证明ms；quote sequence_gap覆盖未实现（计数不能当已证0）；新增16:47捕获率分母/成交归因与r×日额未实现。无实测节点优势或收入。
费用：一级16:49Z与官方Arbitrum文档说明RH gasUsed含父链成本，总fee=gasUsed×effectiveGasPrice。旧通用fixture显式另含L1部分不当RH费用实证；RH ingestion必须标fee包含、不得再次加L1。官方依据 https://docs.arbitrum.io/how-arbitrum-works/inside-arbitrum-nitro 、 https://docs.arbitrum.io/build-decentralized-apps/troubleshooting-building 。
后续只接新scope捕获率/生产字段adapter，不能把本工具partial与mock结果冒充全R2五项就绪。两轮边界已具名，03:30汇总逐项回答；二级不自停节点，不自延窗口。
