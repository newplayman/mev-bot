unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是一次性只读研究执行器。任务 N-J 探针：Morpho Midnight（Morpho 的固定利率固定到期借贷协议，文档 https://docs.morpho.org/learn/concepts/midnight/ ，白皮书 https://morpho.org/whitepapers/midnight-whitepaper.pdf ；市场可带最多两个可选 gate 合约，需确认 gate 是否限制清算人 / 借款人）。只读：公共文档、公共免费 RPC / 区块浏览器 API / 公共 GraphQL。禁止交易、签名、钱包、私钥、资金、桥；禁止 rm/unlink/删除任何文件（只能原位写）；禁止读取环境变量与密钥；禁止注册账户或使用付费 key；无 key 的公共端点 ≤0.5 rps，单次响应 ≤8 MiB，总请求 ≤1500。硬截止 60 分钟，做完即保存退出，不要驻留。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nj-midnight
目标（回答 5 个问题，每个答案必须附原始证据：URL、tx hash/事件日志、响应文件 SHA256）：
1. 协议实际部署的链、主网合约地址、清算入口函数名与事件名（来自官方文档 / 官方仓库 / 已验证合约，附 URL）。
2. 最近 7 天（以你拿到的最新块 / 时间为终点，写明窗口起止 UTC）的清算事件数，只数成功清算；按 (tx, logIndex) 去重；分页要覆盖完整窗口，覆盖不全就写 PARTIAL 并给出已覆盖区间，不要把缺数当 0。
3. 独立清算人数（不同 liquidator/caller 地址数）、top1 事件份额。
4. 清算的最小门槛：最小清算量 / 最小债务 / 是否有 close-factor 或 dust 限制 / 是否有保证金或质押要求。
5. 清算是否需要白名单或授权角色（读合约访问控制：onlyRole / allowlist / gate / keeper 注册）。给合约函数源码片段或 ABI 证据；实在查不到写 UNKNOWN。
附加：若 7 天事件数为 0，查最近一次清算的日期、协议总借款额（TVL）和能否在 0 清算下判断“市场不活跃”还是“采集错误”（给出证据）。
结论句必须由数据变量拼装；不确定写 UNKNOWN，不得写 0 代替；缺失的数字不要编造。参与者 >=3 且无白名单 => 标 CANDIDATE；否则标 NOT_CANDIDATE 并给出原因；证据不足标 DATA_BLOCKED。
交付物（都写在 CWD 下）：probe/RESULT.json、probe/REPORT_CN.md（≤30 行，中文）、probe/raw/（≥3 个原始响应文件及其 SHA256 清单 SHA256SUMS.txt）、probe/probe.py（可复跑脚本，只用标准库）。最后 git add probe 并 commit（英文 message，不 push）。
