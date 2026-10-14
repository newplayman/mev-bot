[ESCALATE] 配对影子actual候选输入尚未就绪；现代码准备在途，未启动影子或新增feed。
UTC 2026-10-14T00:27:00Z。新机受feedguard现录制protected recovery23-0000/23-0001各抽3行，共6；全部仅tx_hash/seq/ordinal/recv_wall_ns/recv_monotonic_ns/from/to/selector/calldata_length与runtime timings，未有candidate_order/arb_plan/完整frame cardinality/boot等字段。样本限制不冒全窗扫描。
源码复核rust_liq_feed/src/main.rs:755 socket只有一次accept，当前原recorder已占消费者，不抢socket或读fd消耗原流。现有owner publisher代码也是单client，部署/实际配置未证。
因此候选JSON种子CLI虽可安全做双quote，却不能声称直接消费这份原录制产生实际V2同candidate配对；现rh_quote进程为0（23:58只读快照）。经济可正/新鲜度/节点增量count仍UNKNOWN，不填0机会。
正在派shadow执行器独立无sender CLI与tests、实际输入→V2 discovery方案，期限00:39Z。需要的具体接口：受保护原owner的本地完整帧与pool-cause发布，以及V2 shadow discovery生成candidate订单记录；若只有单消费者须本地fanout，不能新增上游feed。
当前授权允许record-only shadow，但既有“不手动起停feed/录制”保护未解除，c2不自行重启/改现producer来补接口。已有广播端点实际不存在/字段不足时请一级裁决最小本地接口接入路径；仍不申请新feed连接/付费或延期。
原件 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r2-next-review-20261014T0019Z/shadow-input-readonly.stdout.json；SHA 687eb25d74d8dfa9ca72d54e3b085d823d4c20b7a0040af6bbb8bd07b23b9bd0，只读抽样无钱包/RPC/key2/secret。root shadow日志能力未部署，NOT_RUNNING。
N4原golden已另独核SHA16abd94c…bcc：61唯一nonce257..317，fee26099388538000wei、before1894334490915195/after1868235102377195，残差0。此仅探针现金，不是套利收益，未补造USD价。
