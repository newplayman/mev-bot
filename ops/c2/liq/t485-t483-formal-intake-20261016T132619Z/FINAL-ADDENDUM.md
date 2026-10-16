# T483 追加证据说明

本补充记录只新增交叉引用，不改写已经落盘的 `review.json`、`GAS-BOUND-REVIEW.json`、`gas-plan.json` 或原 `EVIDENCE-SHA256.txt`。

`GAS-BOUND-REVIEW-LINKAGE.json` 将当前静态 `GAS_CODE_VERDICT=ACCEPT` 的独审意见、reviewer 的真实 dispatch SHA 与原 `GAS-BOUND-REVIEW.json` 及 pending gas plan 绑定。ART 执行者 provenance 仍为 `PENDING_ART_COMMIT`，没有虚构 executor PID/UUID/dispatch/output；最终 18 键继续等待 C2 填真实 ART 后重算。

本补充文件及 linkage 的 SHA-256 见 `EVIDENCE-SHA256-ADDENDUM.txt`。主清单仍保留原 SHA，覆盖本补充前已存在的 1,829 个文件。
