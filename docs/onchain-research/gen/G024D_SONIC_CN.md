[DONE] G024D Sonic 离线修复与重对账
> 二级最终部分接受附注：58fefe50仅接受有界原始数据与候选同to离线诊断；15 tests、375raw SHA、两笔真实费用父复跑通过，累计376请求/本轮新增0。Sonic样本2个已知status均成功，0失败只限此分母；三链真实闭合/净利/全窗失败费及G015档位证据待齐，Celo无窗口、HyperEVM仅锚点。无第三审，不继续请求。

- 原窗口：block 80711623–80714204，3599 秒；窗口完整性仍 UNKNOWN。
- 原候选 477，receipt 样本 150；不重新解释候选为套利。
- 原 20 个 fullBlock 仅 30 笔交易；按 150 个候选的实际 `to` 选出 3 个目标地址。
- 同 `to` 命中分母 2，receipt status 已知 2（成功 2、失败 0），未知 0；这是 20-block 样本范围内的结果。
- 样本内已知失败数 0；全窗失败数及全窗失败成本 UNKNOWN。未命中或未覆盖不代表全窗失败为 0。
- 一个匹配样本：`0x4b535467…34f1da2`，目标 `0xbca285…e3e62e5c8`，status 1，执行费 22167550000443351 wei；L1 fee/native 币种 UNKNOWN。
- 原先按全链常见 `to` 做的 3/3/2 receipt 检查只作全链诊断，撤销其对候选同 `to` 失败成本的支持。
- 150 笔候选 receipt 的原结论和未知闭合维持原证据边界；route、net、infra、bot 身份 UNKNOWN。
- 累计 ledger 请求 349，raw response SHA 349/349；本次新增请求 0。
- V4 probe 未执行：NOT_TESTED。来源及 SHA 清单见外置 `gen/g024d/repair-high-result/`。
