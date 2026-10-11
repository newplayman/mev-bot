# G024AW 冻结收益证据索引

- 离线运行：`python3 tools/onchain_research/gen_g024aw_yield_intake.py --input <冻结G027目录> --out <外置目录>`。
- 默认预算 600 个输入文件，含 ledger、dispatch、launch 与实际读取的 body；超额逐路径列为 `NOT_SCANNED`。
- 仅读取原始 `raw/`、`samples_24p*`、ledger、dispatch 与 launch；不发网络请求。
- attempt 主键为 `(caller, call_id, started_at_utc)`；保留每个 ledger 行号及 pre/post locator。
- `call_id` 重启复用按不同 started time 分开；多 pre/post、意图冲突、重复 body 和 basename 冲突排除。
- ledger 和每个实际读取输入的 SHA 都写入 `sha256_manifest.json`；数据输出逐项 SHA 也在其中。
- ledger 声明的 expected SHA 缺失、错误或不匹配时，相关候选只进 quarantine；匹配只说明与 ledger 绑定，不证明来源真实性。
- HTTP SUCCESS 不覆盖 JSON-RPC error；HTTP 429 与 RPC 限速错误按各自原 locator 记录。
- `quote_rate_cells.json/csv` 给出原值、JSON Pointer 或 CSV row/column、原文件 SHA、身份、币种和单位提示。
- 每个时间字段另列 locator 与原始值；时间单位、时钟同步及 exchange/block/collector/HTTP 对时未知时均保留 `UNKNOWN`。
- base/share/underlying、currency、unit、decimals、direction 与时间字段分别保留，未绑定则为 `UNKNOWN`。
- `exchangeRate` / `convertToAssets` 只是候选；需原 ABI/params 绑定才可成为实际 rate。
- source marker 只作分类；endpoint URL 只证明请求意图，不能证明实际 DEX quote。
- exchange event、block、collector receive、source timestamp、HTTP started/ended UTC 分列；时钟同步未知。
- 不把 weETH 与 eETH、ETH 与 USD 等同；无原证据不换汇、不比较净价差或资金门槛。
- 两个时间点不证明持续覆盖；不推导 24h、7d、净收益或 G015 结论。
- 实测：`python3 -m pytest -q tests/test_gen_g024aw_yield_intake.py`，含冻结原证据重放及注明为模拟的缺陷夹具。
- 本索引不构成旧 G027 第三审或审批。

一级常设裁决下父第二最终有界接受：185输入SHA/5输出复跑一致/27原cell与181请求字段深比通过；7tests。仅证据索引，G027母任务与净利/G015未据此接受。默认600预算已验证；小于必需元数据文件数的预算参数未验证，勿据此宣称硬预算覆盖。
