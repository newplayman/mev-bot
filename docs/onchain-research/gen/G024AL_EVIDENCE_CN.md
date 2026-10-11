# G024AL：X Layer 冻结样本原 RPC 证据

- 范围：只读 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ag`；源交付尚未验收，本报告不视为接受。
- 最终窗口 block 72907202–72910802，timestamp 区间 3600 秒；219 候选，样本分母 50。初轮 28 请求失败与成功轮 224 请求分开；X Layer ledger 累计 252，三链 ledger 合计 254。
- stdout 的 task_total_cumulative 出现 90/762（后者重复累计三链数）；ledger 逐链 pre 计数 1/1/252 得 254，作为累计实数依据。
- 最终成功窗口按其唯一 manifest 定位 50 个候选副本；生产 audit 对每个 hash 将复制 tx/receipt 与 ledger SHA 验证的原 RPC result 深匹配。副本缺失、重复、冲突、坏 SHA 或原 body 缺失均显式失败。
- 事件使用运行时 Keccak 与严格 V2/V3 Swap shape；按 receipt logIndex 排序，每 tx 独立输出 emitter、topics、data、hash、block、index。
- 复建候选 219 与最终轮一致；样本有 134 条严格 Swap 事件、shape 异常 0。getLogs 仅比较标准 shape V2/V3 Swap 的 address/topics/data/transactionHash/blockNumber/logIndex 多重集，最终成功窗内 50/50 匹配、0 差异；Transfer 与其他 topic 不混入。查询 filters 未冻结，结论限于这 50 个样本及可见窗口。
- Transfer from/to 仅为日志观察；emitter 不等于已验证 pool，topic 不证明协议，地址不证明 bot 或经济闭环。
- 池/token/native/L1/USD/net/infra/完整失败率均 UNKNOWN；G015 证据待齐。
- 原始首交付 `gen/g024al/out/` 保持不变。修订 JSON/CSV、汇总、CLI stdout、pytest stdout 与文件 SHA 清单位于 `gen/g024al/repair-offline/`。
