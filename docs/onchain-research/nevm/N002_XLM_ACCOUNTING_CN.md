[DONE] N002-XLM 特定账户严格子集复核

仅对源 run 缓存的 6,375 笔交易做离线 hash join；总体筛选为原生 XLM 同资产 self-loop 的 350 候选。命中：operation sender=outer source 148；sender=fee_account 152（其中 148 同时也是 outer source，4 笔 outer source 不同）；gross>fee 349；成功交易 46。

sender=outer source、operation_count=1、gross>fee、path≥1、成功 的交集为 0。另有 3 笔满足 sender=fee_account、operation_count=1、gross>fee、path≥1、成功；三笔 outer source 均不同于 actor，因此没有把 outer source 控制权归给 actor。三笔逐笔调用 operation/effects 并跟随 effects next 做空页检查，共 9 次 GET，间隔≥2.2s，均 HTTP 200。

- `bea4fe70e76de76969bf36bcab9b0314957740cd7063e5cf749c8eb2f853387a` actor `GD77RS525TLPXBSFTZSHDEVDSCDO3NQBTATLRJQVHBOTKUC2PMGPTQEF`；outer source `GCNGUEAZHR64NUVF2DUDAT5YB3X4Q34X3ZNXE26H3P64K7VOD6LS56LH`；operation_count=1；XLM Δ 692−fee 200 = **净 +492 stroops**；path中间资产 3；撮合为 2 个订单簿 offer 与 2 个 LP；无其他 account_credit/debit 资产事件。
  原 RPC gzip `ledger_64840646_tx_p1_1791564911441_43273b60b4.json.gz` SHA-256 `1fc56171810b1acdb198f1222b0389c26af1ce55fbe7ae70d524b5e80e8cedf0`。
- `a07783d2bc68b0fefe84c6176d06bd51693cebce3784582315d3ce5b7c7695c9` actor `GD77RS525TLPXBSFTZSHDEVDSCDO3NQBTATLRJQVHBOTKUC2PMGPTQEF`；outer source `GDWX4MM6V3R5YSCX6KT7EGFITKMMKG2C4UJ6PEGVFYKMOCY26FJTFU7T`；operation_count=1；XLM Δ 619−fee 200 = **净 +419 stroops**；path中间资产 2；撮合为 2 个订单簿 offer 与 1 个 LP；无其他 account_credit/debit 资产事件。
  原 RPC gzip `ledger_64840732_tx_p1_1791564928930_a17319558f.json.gz` SHA-256 `b3fa1da20a569d045a40a840b9f4a503ad12d8e4359abfc9300be85b3fdc9793`。
- `32593ba5d5f1797c70215f9b14250fe87f98c242dd6c8b05822dc6fb6edc0bcd` actor `GD77RS525TLPXBSFTZSHDEVDSCDO3NQBTATLRJQVHBOTKUC2PMGPTQEF`；outer source `GCNGUEAZHR64NUVF2DUDAT5YB3X4Q34X3ZNXE26H3P64K7VOD6LS56LH`；operation_count=1；XLM Δ 1062−fee 200 = **净 +862 stroops**；path中间资产 2；撮合为 1 个订单簿 offer 与 2 个 LP；无其他 account_credit/debit 资产事件。
  原 RPC gzip `ledger_64841672_tx_p1_1791564942224_ea039c6d7f.json.gz` SHA-256 `40d3a850dda41bbe4c196ab38651c899689c0e04077ed1182c2ff00d9873ba4b`。

支持的结论是这 3 笔 actor=fee_account 的账户级净正案例；fee 从同一 actor 账户扣除。outer source 与 actor 不同，关系未知，不推断为同一控制方。sender=outer source 的严格成功交集为 0；不能据三笔外推总体 CI、失败费率或样本利润。原始请求响应、effects、交易 hash/sender 和全部 gzip SHA 清单见同目录 `evidence.json`、`RAW_SHA256SUMS.txt`。

二级复核：三份原始RPC gzip SHA匹配；successful=true、operation_count=1、fee_account=actor、fee200；effects按actor整数求和仍为692/619/1062，其他资产credit/debit=0，扣fee后492/419/862。三笔合计已观测净增加1773 stroops=0.0001773 XLM；只对应这三笔账户级案例，未定价、未扣该账户其他失败费、不是24h群体净利。
浏览器：[bea4fe70](https://stellar.expert/explorer/public/tx/bea4fe70e76de76969bf36bcab9b0314957740cd7063e5cf749c8eb2f853387a)、[a07783d2](https://stellar.expert/explorer/public/tx/a07783d2bc68b0fefe84c6176d06bd51693cebce3784582315d3ce5b7c7695c9)、[32593ba5](https://stellar.expert/explorer/public/tx/32593ba5d5f1797c70215f9b14250fe87f98c242dd6c8b05822dc6fb6edc0bcd)。
完整证据目录：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xlm/final_accounting_20261009T172009Z；前期错误目录20261010T171329Z已作废保留。
