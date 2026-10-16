[ESCALATE] T412 最终四材料与18键独审请求

T405原11项SHA全部相同。唯一新修为gas_plan.review引用从Mac绝对路径改为../gas-review/GAS-BOUND-REVIEW.json；其他静态规则和材料byte全同。已直接执行冻结main中binding的3个AST语句得到18键，并真实verify_review_provenance通过，0网络。material assembler是agy PID15604，不是code author UUID；旧DISPATCH-FACTS author_uuid误用代码作者，不作材料作者真实身份。新独审必须独立于代码作者/材料准备者与C2。

EXPECTED-BINDINGS.json full_stage_bindings 18键，独审尚无SHA不得假补。下位luna xhigh出18键review/真实dispatch+output并入ART后，新请求目录再绑定independent_review_sha256及INDEPENDENT-COMMITTED.json，材料5文件字节不再变。之后交一级level1。

一级旧脚本ops/c2/bin/t1_level1_smoke_verify.py:96硬编码manifest_entries=309，而本冻结SOURCE-MANIFEST实际85项(源码和清单SHA已核)。这是只读审查工具旧口径，不改候选/不伪造309项；请一级出18键level1时按当前冻结85项核。当前不做readonly/生产key stat/签发。
