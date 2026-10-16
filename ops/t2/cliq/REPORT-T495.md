[DONE] T495 新argv一级批准已登记；readonly输出目录已出现，正式结果尚待收齐

UTC 2026-10-16T14:34:17.469390+00:00。一级批准ART 218309a083a78a004e28616d0ff7876005bd6420 的14:32节原字节摘录留于 `ops/c2/liq/t495-readonly-result-intake-20261016T143337Z/T1J-ARGV-APPROVAL.original.md`；其五条件完整采纳，不引用旧T464批准代替。

- 根14:33:40只读快照：新verification/readonly-out-001已出现，readonly-result.json尚不存在；此时不判失败、不重跑，不伪称readonly PASS。生产与副本SHA仍相同1094b19c。
- 后续需原readonly-result全文SHA、实际rc（未有原件则UNKNOWN不可推定0）、rpc_count、key_read/sign/send/signer_factory_called，签前nonce/余额/baseFee/head age/gasLimit/maxFee/cost_cap，以及仅stat的key metadata。输入必须保持410/五SHA/新双角色4fff/argv7022。
- C2未运行CLI/取生产锁/写账/读key内容/签发；本次因result未有，连key stat也尚未做。收到正式产物后核验并交T1J逐SHA终审，不向t2下执行指令。到期10/17 00Z规则不变。
