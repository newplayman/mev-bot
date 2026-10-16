# T329 T315缺状态补齐真实性独审技术复核报告

## 1. 审计基准与执行上下文
- 复核者 PID: 73111 (来源: dispatch.json actual_pid, 运行状态: RUNNING); 被审作者 PID: 27863 (运行状态: EXITED)。
- 候选根目录: wt-liq-missing-state37-20261016T003232Z; 独审新根目录: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-missing37-independent-20261016T014008Z/evidence-20261016T014008Z。
- 约束遵守: 0 新链 RPC、0 启动 collector/resume 扫描、Mac 内存峰值 < 300MB 流式读大 raw (82,143,423 bytes)、0 签名/0 资金放行。

## 2. MANIFEST 与哈希核验结论
- Pinned 文件总数: 15 个; 本地物理 SHA256 与字节匹配数: 15 个 (不匹配数: 0 个, 差值 0)。
- 物理路径差异: AMD 端 tools/build_manifest.py 实置于根目录 build_manifest.py (SHA 一致均为 664c2178cf48); AMD 留有 39 个 scratch/ 未声明原件。

## 3. 原始 RPC 记录独立抽核 (4项)
- V3 slot0: id=99212, 池 0x16679e2a, 块 88416721, 返回 6 words (192 字节, 标准 V3 为 7 words/224 字节, 差值 -32 字节), sqrt=923723376378411030784260, tick=-198210, req/resp SHA 吻合。
- V3 bitmap: id=648, 池 0x16679e2a, 字位置 -80 包含 1 个置位 tick, 窗口 ±2 仅覆盖局部 5 个字 (1280*ts), 超出区间不可报价。
- V4 Initialize: id=54596, 块 79110659, 计算 keccak256(PoolKey) 精确匹配 topic1 (差值 0); 确证仅为静态元数据, 缺少 N-1 动态储备。
- V2 fee: 调用的块高为 latest (89669754) 而非历史 N-1 (差值 +1156796 块); 动态池 0xa61e9c7b 模拟 200bps 差值高达 +4.039e18 wei, 100bps 差值 +2.693e18 wei, 无法达成 0 diff。

## 4. 候选脚本安全缺陷扫描
- resume_v4_scan.sh: 第5行使用破坏性覆盖重定向 (>) 覆写 long_scan.log; 第6行伪造硬编码 PID 0 回显。
- long_v4_collector.py: 破坏性写模式 (open w); 缺少区块高度游标持久化 (硬编码 47M); resp.read() 无 response cap 上限控制; 异常捕获仅收缩 span 并跳过故障块段, 无恢复扩容机制。

## 5. 37 笔 FullTx N-1 完整字段 Readiness 裁决
- 候选声称: 已消除/判定 27 笔, 待长采 10 笔; 裁决: 将池型识别/补Key等同于 quote-complete 属于逻辑越级。
- 判据退化: 9 笔交易 (TX 03,09,23,27,28,30,31,33,35) 因收据无池且 N=None, 状态分母为 0, 判定为 DEGENERATE 并剔除。
- 有效样本 (28 笔) 字段 Readiness 审计结果:
  * N-1 状态完备 (state_complete): 仅 2 笔 (TX 13, 17 纯 V3), 占有效样本 2/28 (7.14%);
  * 代币税完备 (tax_complete): 0 笔 (占 0.00%, 全 37 笔代币转账税率均未确证);
  * 报价可执行 (quote_executable): 0 笔 (占 0.00%, TX 13, 17 缺 6-word 代理适配器且税未知)。

## 6. 最终裁决与资金放行决议
- 结论变量: audited_quote_executable_count == 0; 结论为负是预期且事实本位的真实结果。
- 决议: REJECT_CAPITAL_RELEASE (拒绝放行资金); 不得将中间状态元数据放行为可交易报价。
- 交付物: review.json, t329_37_readiness_matrix.json, t329_m3_schema_spec.json。
