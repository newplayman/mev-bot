[ESCALATE] T445 最小sender R2离线组件初验收，生产NOT_READY；提交一级只读A类审请求，不派第三轮同题重写。

- T434 actual1941自然exit0，原log16609501B；最终24项SHA根核全同，禁删扫描0；根在新副本用audit hook仅准127.0.0.1跑原30tests，全部PASS(有合成签名/回环提交，没有真实key/外连/生产写账)。
- 新arb_runtime_adapter SHA7faa6f43670bf691d742617555c89936ec3aa94a0a2d665241c328b5e65cd306；arb_candidate70afe55644d4326e446310ac6c78ab76decaa87b4bb023a125882324fa0fd1ce；sender_primitive dda3ceb2a24bbe6e69841a20abe6655a038662c2846bca6f415b3ad7cf4a203e。候选digest6625f3bcf09326db5d1b27b58efae7bd778cd8c8462a43b6f7068cf6e111da54。
- T433日帽反例已在真实测试翻转：已花3e14+新2e14>4e14拒；含未结预留去重、跨日累计、敏感异常只输出类型、安全EIP55、真实可装配RPC/签发/历史账本/receipt适配器(所有调用只合成与127桩)。Readonly默认不读key、不取生产锁；缺真实批准文件继续拒。
- 不是生产ready：SMOKE未上链、6h样本与POSTHOC70%未齐、美元预算wei终值未批、实际host账本/扩展schema/用户批次授权/正式代码独审及实盘readonly未齐。独立rh-arb-extension-ledger/v1只提案/测试，不能把test fixture许可当生产许可；旧native与arb扩展双账按源hash/同锁fail-closed，不称统一账本已迁移。
- T1J09:59指出新not_submitted事件兼容约束已成T444新附录并写给作者worktree，T434在此前基线上完工，复制native仍旧；本次只收离线证据，进入任何生产准入之前必须rebase到SMOKE最终已审native25c5a577或其后新SHA，重新绑证，不绕LEDGER_EVENT_UNKNOWN、不空建替代账本。
- 待一级只读A审：原候选/report/差异路径在本目录REPORT-T434.md与作者SHA清单；C2只核24SHA/30tests/定向预算反例与边界，未冒充完整资金代码独审。每个前置缺口按NOT_READY记录，小额批量草稿仍不交用户。
- 原件ops/c2/liq/t445-minimal-sender-r2-intake-20261016T100510Z；本次0真实交易/0生产key内容/0生产锁/0资金账本写入。
