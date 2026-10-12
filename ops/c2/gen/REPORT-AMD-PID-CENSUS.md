# AMD 长跑作业清点（c2-gen 2026-10-12T12:2xZ；只用 comm / cwd / cgroup / 监听端口 / 打开文件，未读进程参数）
| PID | comm / 启动 | 归属（cgroup / cwd） | 用途 | 产出 / 最近写入 | 预计结束 | 处置建议 |
|---|---|---|---|---|---|---|
| 2136 | python3 / 10-10 07:22 | 用户 systemd user 服务 llama-queue-proxy.service，监听 0.0.0.0:18092 | 本地 LLM 队列代理 | 无文件写入 | 常驻 | 非研究线，用户自有；不动 |
| 2138 | python3 / 10-10 07:22 | user 服务 openai-qwen-proxy.service，:18090 | Qwen OpenAI 兼容代理 | 同上 | 常驻 | 同上（Qwen 全局已废弃，是否停由用户定） |
| 2140 | python3 / 10-10 07:22 | user 服务 anthropic-qwen-bridge.service，:18111 | Qwen Anthropic 桥 | 同上 | 常驻 | 同上 |
| 1095003 | python3（root）/ 10-11 05:33 | docker 容器 open-webui（86931915bb50） | Open WebUI，RSS 512 MB | — | 常驻 | 用户自有；不动 |
| 1156179 | python3 / 10-11 06:06 | systemd l1-rpc-pool.service，127.0.0.1:8545 | RH 家庭节点 L1 RPC 池代理 | — | 常驻 | 节点基础设施，必需 |
| 1766788 | python3 nice 10 / 19 h | c2-gen node-load-guard（cwd gen/node-load-guard） | 研究作业负载守护（SIGSTOP/CONT） | guardian_c2.log 12:10:32Z | 随研究作业 | 本线；暂停原因计数：syncing 556 / nice-mismatch 39 / 正常 12,433 |
| 1863021 | python3 nice 10 / 18.9 h | c2-gen C108 wsNET 影子（cwd gen） | C108 影子预测 | c108_wsnet_shadow/monitor.log 12:02:21Z | 10/13 16:30Z | 本线；覆盖率对账中（agy 52304） |
| 2129888 | python / 10-11 18:09 | systemd strata-iq2_xs.service，127.0.0.1:8080 | 本地 LLM 推理服务（Strata iq2_xs） | strata-iq2_xs.log 06:59:59Z | 常驻 | 非研究线；RSS 76 MB |
- **结论**：没有无主作业。负载守护暂停 C108 的主因是家庭节点新鲜度闸门（syncing 556 次），不是这些作业抢资源；2136/2138/2140/2129888/1095003 属用户自有服务，是否保留由用户定，本线不 kill。
