# T327: T323 离线绑定器非作者独审报告

## 1. 独审裁决与核心结论
- 绑定器代码与离线验证审查裁决: PASS (tests_rc=0, replay_rc=0, deletions_hit=0)；业务资金放行裁决: HOLD/REJECT (status=DEGENERATE, eligible_n=0, used_n=0)。
- 准确度判据结果: eligible_n=0，used_n=0，minimum_n=5，状态标定: DEGENERATE。
- 差值计算: 无法折算，原因是缺少受信任的同状态冻结报价记录 (eligible_n=0, used_n=0)；本轮坚持负结果是合法预期结论，绝不以事件利润抄袭充当 local quote，绝不放行资金。

## 2. 审查员与作者元数据 (真实 PID 溯源)
- 复核者: 模型=gemini-3.8-flash (effort=high, kind=agy2)，真实 PID=73096 (源自 dispatch.json，存活)。
- 作者: 模型=gpt-6-luna (tier=xhigh)，PID=55737 (状态=exited)。
- 候选工作树与交付输出: MANIFEST-v2 SHA256=7189fa023ca64ff1eaecc310edaa2a5dc0514cdb493f0b1e12b156e2ba976916，收录条目数=187，文件完整校验 0 缺失 0 不符。

## 3. 旧 .exit 疑问溯源与前台复跑证据
- 真实 rc 机制分析: capture.py 第 13 行使用 f"{proc.returncode}\n".encode()，文件大小 2 bytes 系 "0\n" 的 ASCII 长度，此前被误判为退出码 2。
- 排他写入机制: capture.py 与 write_new 均使用 open("xb")，重复执行因文件已存在触发 FileExistsError 返回 2。
- 前台复跑结果: 15 项单元测试前台实际复跑 stdout=0B, stderr=2553B, returncode=0；离线重放 returncode=0。

## 4. 真实根反例 (T320-ROOT-COUNTEREXAMPLES.json) 拦截检验
- 原件路径: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t321-newheads-intake-20261016T0100Z/T320-ROOT-COUNTEREXAMPLES.json (SHA256=d0fb3ade4d7e819de1503ab0ecc3267c8009dc4a95db87c94a994455ff9c9623)。
- 变异拦截情况: 原件 5 类变异 (unbound_sha, wrong_parent, wrong_N, wrong_calldata, arbitrary_local) 在旧 T320 均误判为 SIMULATION_SUCCESS；经 T323 绑定器执行后全部被精准拦截，拦截率 5/5 (100.0%)，无一漏网穿透。

## 5. 原始 Raw 请求/响应抽核 (3 组逐项对账)
- HIST_01: Req SHA=2c5a4fb10fb451c2..., Resp SHA=76d4a1f840d5681c..., id=998006, calls=31/31, 状态=0x0 (REVERT, exact_profit=None)。
- HIST_02: Req SHA=eb8f55ad824e3d74..., Resp SHA=6ee784965abb297a..., id=998008, calls=46/46, 解出 ArbExecutedN exact_profit=10598026718256 wei。
- HIST_03: Req SHA=8e9ddc53e14a5f6e..., Resp SHA=7695fafa0a76322f..., id=998010, calls=62/62, 解出 ArbExecutedN exact_profit=13992857631259 wei。
- 对账结论: 抽核 3 组与报告数字及 REPLAY-RESULTS 严格相符，差值=0。

## 6. 绑定器安全性与无法供真 4would 输入缺项清单
- 语义绑定安全: 本地 quote 校验源码硬编码白名单，manifest 不可被 caller 随意重写；params[1]=N-1；executor 地址严格过滤。
- 无法供真 4would 输入缺项 (共 5 项):
  1. 缺少 blockOverrides (number, timestamp, baseFeePerGas) 证明
  2. 缺少 prefix 完整交易语义 (type, nonce, accessList, gas) 证明
  3. 缺少 prefix receipts 原件以证明前置交易执行状态与哈希对齐
  4. 缺少 canonical 块前后原件 (block_before_path, block_after_path)
  5. 缺少在源码白名单 FREEZE_MANIFEST_SHA256_ALLOWLIST 中登记的 frozen local quote manifest

## 7. 执行边界合规
- 扫描删除调用: 扫描 6 个文件，命中 rm/unlink/shutil.rmtree=0 处。
- 环境边界: 0 RPC、0 SSH、0 联网、0 密钥/钱包/部署变更、无后台子模型转派。
