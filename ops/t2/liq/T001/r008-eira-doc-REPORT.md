[DONE] R008 Eira公开文档与条件发送机制二次交付报告

## 1. 官方规范与免费限额 (获取: UTC 2026-10-09, https://eiranodes.dev/docs/limits-and-errors.md 与 send-http.md)
- 免费限额: Sustained 2/s (20/10s), Burst 5/s, 日上限20,000笔; 单IP全请求20/s, 单包<=32KB; 满载HTTP 429 (-32005)。
- 去重与限制: 同entry 30s内重发返回相同结果不计限额; 跨entry报-32006 (already submitted)。遇-32000 (outcome uncertain)严禁自动重试或换region绕限。
- 字段语义明确: 源码options.Check首参校验l1BlockNumber而非L2；blockNumberMin/Max为L1块高，切勿硬映射RH L2块高。

## 2. 接纳路径与出块时序限定推论 (源码: go-ethereum@51d716c 与 nitro@ccc5c82)
- 完整调用链路: conditionaltx.go#L33(SubmitConditionalTransaction) -> apibackend.go#L737(SendConditionalTx) -> backend.go#L114(EnqueueL2Message) -> sequencer.go#L614(PublishTransaction) -> #L780(入队txQueue) -> #L789(PreTxFilter)。
- 时钟门控推论: Nitro Sequencer是在出块PreTxFilter阶段以构建中header.Time执行options.Check(txoptions.go#L79)；但若前置RPC/网关以已落链CurrentBlock.Time预审，当latest.Time < S0时会直接被拒，须待首个S0块落链后方可接纳，将损害第一S0块idx1的抢占时机。
- 生产边界: 以上仅为Nitro开源实现推论，EIRA/RH生产端真实队列、前置网关过滤及内部时钟机制完全为UNKNOWN。

## 3. 语义纠正与Nonce/对账严格约束 (纠正绝对化表述)
- 拒绝非Receipt: PreTxFilter通过不保证上链成功(受重组/回滚/抢跑影响)；协议拒绝更不是链上最终状态，对账状态必须严格独立。
- 严禁凭-32003自动复用Nonce:
  - 反例1(同码歧义): EIRA HTTP 403 (Key blocked)同为-32003，误判将导致错误复用或乱序；
  - 反例2(聚合与未知态): 多entry聚合路由/网络超时可能返回-32000或伪错误，实际tx可能已入块。
  - 约束: 只要outcome未知(含-32000/超时/截断)，必须标定为UNKNOWN并通过只读节点对账，严禁自动释放nonce/预算或重发。
- 生产实盘约束: 真实路线未实测，开源逻辑不代表实测结果；不承诺可提前hold等待；不评资金动作授权。

## 4. 证据文件与公开来源校验
- 官方Docs: https://eiranodes.dev/docs/send-http.md / https://eiranodes.dev/docs/limits-and-errors.md
- 官方源码: https://github.com/OffchainLabs/go-ethereum (commit 51d716ccf8293072077feb9764d63d73f5e4ff20)
  https://github.com/OffchainLabs/nitro (commit ccc5c828d9ea22f161efc784bac4d4a6559b7e59)
- 证据片段文件: scratch/r008-evidence-snippets.txt (SHA256: 4c4bba26df3360024e0bb04032b7d1d4d3c601816d2a044b79a49a024b27505f); 原始官方文档及固定commit源码响应、状态/时间/URL/SHA和curl原始输出: scratch/r008-source-fetch/
