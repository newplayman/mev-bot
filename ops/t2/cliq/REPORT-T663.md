[DONE] T663 T657获批一次0RPC暂存+默认preflight已执行且收尾核同

仅执行c009981a清单step1+2，原argv不改；stdin以同次读取并核SHA的eb29bcc1原bytes交SSH。receiver/包225dae43执行前均重核。
- step1 transport+stage：23:55:56.758838Z结束，rc0/stderr0，固定/data2/liq-t640-prepared-20261016T225217Z，29成员。
- step2 default preflight：23:55:57.020983Z结束，rc0/stderr0，PREPARED_OFFLINE_ONLY_APPROVAL_REQUIRED；5请求/run_authorized=false/network_used=false；carry55行/27次/6309,5686,3854582。静态blocking_gaps字符串原样保留，不伪改成生产放行。
- 后核仅文件/共享读锁：23:55:57.236255Z rc0/stderr0，29成员SHA/bytes全同；carry aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f未变。
完整argv/start-end UTC/rc/stdout/stderr、frozen stdin与后核原件在 `ops/c2/liq/t663-t657-approved-zero-rpc-stage-preflight-once-20261016T235548Z`。ARTIFACT-MANIFEST逐件SHA。

没有执行清单step3/4，不创建approved=true/审批文件，无--run/节点RPC/生产钱包动作；未重试/删除/换路。余5仍待T1K绑定实际contract/审批整文件SHA后另批。T659备选增量不用于此次暂存。
