# T611 同一T605作者继续，只离线收口（本轮用户最新纠错）
SCOPE：复用你现有ROOT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t605-t600-collector-luna-high-20261016T205503Z/evidence-t605-20261016T205503Z，新版本/新唯一证据目录，不覆盖v9与旧失败原件。原v9 SHA ee84edafe53eb1a495197fc3339f6d400bf07e620d5b3326592f4b99df7b42d1 不合格，不是获准执行的脚本。仅准备，0 RPC/0 SSH/0远程暂存/0启停/0 key/钱包/锁/账/STOP操作，不启动采集。不得另派代理。不改27原始请求/T600 body/N/owner/minProfit/原calldata。

1. check_health现在chain字符串0x1233是假常量：4663正确0x1237，0x1233=4659。严格解析RPC十六进制数值再==4663；独立常量断言0x1237 PASS、0x1233拒，并拒坏格式/类型。mock不得复用同一错误expected常量自证。最后非作者必须核本项。
2. RESPONSE_CAP硬帽16MiB必须限制真实transport读取和原件写入：禁止CAP+1、<=CAP循环多读；读到cap无法证EOF则标截断UNKNOWN并停止，不读额外1byte证明超界。应先预留响应上界或以剩余额度约束读取；已读累计+请求+响应总256MiB也必须是硬上界，不能先落响应后判累计。未知Content-Length/chunked/HTTPError正文都须同帽，redirect/重试拒绝，5rps/总32/历史25k不变。允许保守提前拒绝，不准超界后称符合。
3. 重跑22旧离线mock及链正反例、exact cap/cap+1/chunked边界、累计剩余不足/恰等、HTTPError、O_EXCL与并发carry测试。fake响应必须记录实际read/write字节，证从未>cap/total，不能仅断言最后status。所有测试网络全阻断，无监听。保留旧v7/v8/v9错误与旧mock“绿”原件；局部diff与新实际结果说明纠偏。
4. 更新最终脚本/精确argv/执行主机/manifest与独立核验请求（含chain+两硬帽），只指新最终脚本，不执行--run，不建远程共享carry。最新carry与旧writer退出核验仍是未来执行前置，未核不伪称已核。实际主机d3-111-claude仅未来许可；只family endpoint无Ohio fallback。
5. 收敛交付：最终脚本SHA、局部diff、测试名/原stdout/stderr/rc、全交付manifest、精确argv、实际0网络证明与仍待批清单。所有面向本级的命令输出≤200行/12KB，禁止无路径git status/全日志刷屏；最终回复≤20行。不要反复刷旧源码/全历史输出。当前仅同作者修复，交后需独立非作者核+一级执行边界批准；绝不启动RPC。

本轮只可用gpt-6-luna/gpt-6.1-sol，当前你是同一luna high会话。资金六pin不触碰。
