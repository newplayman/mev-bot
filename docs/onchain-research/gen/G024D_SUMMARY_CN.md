[DONE] G024D 离线修复结果
> 二级最终部分接受附注：58fefe50仅接受有界原始数据与候选同to离线诊断；15 tests、375raw SHA、两笔真实费用父复跑通过，累计376请求/本轮新增0。Sonic样本2个已知status均成功，0失败只限此分母；三链真实闭合/净利/全窗失败费及G015档位证据待齐，Celo无窗口、HyperEVM仅锚点。无第三审，不继续请求。

- 本次只读已保存 ledger/raw；新增 RPC/HTTP 请求 0。累计 376 dispatched requests、752 pre/post ledger events、375 response bodies，SHA 匹配 375/375。
- 唯一无 body 请求为 Celo `celo-000001`：SSL EOF。Celo 链身份及后续证据 UNKNOWN。
- Sonic 窗口 3599 秒；HyperEVM 窗口 3600 秒仅锚点，日志未覆盖且 rate limited 后 GLOBAL_HALT；原证据保留。
- Sonic 原 150 个候选交易 `to` 的前三地址与全链常见 `to` top 3 不同，重算只用候选地址。
- Sonic 20 个既存 fullBlock 共 30 笔交易；候选 `to` 匹配分母 2、已知 status 2、未知 0、已知失败 0。该 0 仅限匹配的样本交易；全窗失败数和成本 UNKNOWN。
- 样本执行费用按 `gasUsed × effectiveGasPrice` 计 wei；native 币种与 L1 fee UNKNOWN。未取得 receipt 的交易标记 MISSING/UNKNOWN，不填零。
- 撤销旧 3/3/2 全链常见 `to` receipt 抽查对候选同 `to` 失败成本的支持；它仅是全链常见接收方诊断。
- 原 150 候选 receipt、Sonic 两条 raw pair、runtime keccak 源签名证据维持既有范围；不据此主张套利或净利润。
- route、fees 完整性、net profit、infra、bot 身份、G015 分类均 UNKNOWN；V4 NOT_TESTED。
- 代码修复：missing tx 仅保留 hash，其余字段未知；派生 JSONL 重跑可按 hash 去重，并可写入 `--output-version` 新目录。
- 外置逐项 raw SHA 与 reconciliation、实际 stdout、SHA manifest：`gen/g024d/repair-high-result/`。
- 离线测试：`pytest -q tests/test_gen_g024d_collector.py`。
