# Echelon 30 天清算普查：部分接受
窗口：2026-09-11T11:23:28.735056Z 至 2026-10-11T11:23:28.735056Z（右开）。
两档结束，状态 DATA_BLOCKED_PARTIAL；清算数、清算人数、top1、奖励、日净均 UNKNOWN。
当前 mainnet 包与 LiquidateEvent ABI 仅证明当前部署，不证明历史所有世代。
官方 SDK 已取源码与目录；所取 client/docs 未见事件历史入口，不推断所有免费源都不可用。
直接 scripts::liquidate/liquidate_fa 窗口查询返回空列表，仅属该过滤器观察；不能覆盖 router 内部调用，不判协议零清算。
包账户历史查询 HTTP408，一次重试 HTTP429，随后停止；没有绕过配额或注册 key。
high 新增13响应75928bytes，逐份独立SHA/大小通过；SDK tree、空查询、429三响应内容已抽查。
实际7项 helper 自测通过，不是清算会计 decoder 验证；principal!=reward 字面断言不构成金额证据。
独立反例：coverage_complete=True 但关键指标全 None 时 helper 仍 ABANDON；不接受该判据代码，不合入工具。
当前 RESULT 实际 coverage_complete=False，故保留 DATA_BLOCKED_PARTIAL；缺数不作零。
实际 ledger SHA256：6a16911d500dc2bcb201a70d51e05291fb139a24e28f1a192b611afe77af7777，匹配 manifest；原 DELIVERY ledger SHA 已过时，以此为准。
原始证据：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ni_echelon/20261011T112328Z/high/。
交付来源83be6ae3；原交付冻结 ops/t2/nevm/NI_ECHELON/ACCEPTED_PARTIAL_T101；独立核验 T2_AUDIT_T101.json。
按两轮规则收口，无第三轮。免费完整事件源与升级世代/成功状态/真实角色证据齐备后才能重新普查；当前不判放弃、不派经济深挖。
