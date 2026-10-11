[BLOCKED] R044F 构建产物部分验收；来源与回放条件未满足，不放行在线影子。
三级75fcb368/报告d52a922d；Darwin arm64构建exit0，52.83s；根复核file与实际二进制SHA一致。
二进制SHA256 7855561ce9f2ab65fc790a398537129a969f952b6a0488518bb289f02ff01ec2。
候选源码b2e94381；Linux d343的源码对应UNKNOWN，不能宣称“已证同源不同二进制”。
冻结11 pinned核验通过；52,509行RPC响应只有ts/methods/response_raw，缺请求params/request_id，corpus/tape亦缺。
真实Rust端到端重放未完成，比较0/0为DEGENERATE，semantic diff0不算一致；放行条件未满足。
根3个原测试通过；补真实empty/nested反例及helper小修：空比较不MATCH、嵌套cycle/signals差异不漏、输入齐也仅NOT_RUN。
缺文件/hash mismatch反例已有真实CLI验证；工具输出不能替代Darwin实际运行决策。
构建binary外置codex-t2/artifacts/r044f-final/target/aarch64-apple-darwin/release/rh-engine；原始buildlog、平台、输入manifest保留。
旧NOT_RUN包未删除；本轮包out/r044f/final；证据T001/R044F-ROOT-REVIEW.json。
后续需一级决定如何取得d343准确源码与可重放输入，或家庭Linux原binary方案；家庭账号/Tailscale仍用户事项。
本轮无家庭节点访问/外部RPC/真钱/2h影子启动，不擅自新采集或改engine；已notify一级。
