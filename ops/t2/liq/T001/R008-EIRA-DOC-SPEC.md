unattended, do not ask Proceed.
你是t2-liq三级agy gemini-3.8-flash-medium，R008公开文档与条件发送机制研究。独立工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r008-eira-doc branchliq/r008-eira-doc。读本线ops/t2/PROTOCOL_CN.md及INBOX R008。最多5项：
1. 实际获取primary文档https://eiranodes.dev/docs/send-http与同站limits/errors，确认完整method params、conditional timestampMin/Max单位hex、az3端点、header key引用、32KB/no batch、dedup同entry/跨entry差异、rate/error枚举。报告链接与读取UTC，不抄整页，只必要短引语<=25英文word/source，其余自己总结。
2. 查Arbitrum官方文档/官方Nitro github源码里eth_sendRawTransactionConditional的timestampMin/Max语义：条件失败会立即拒绝还是等到未来？检查在哪个块/哪个阶段（admission/sequencer），条件成立是否保证最终包含time？只primary sources，无法确定UNKNOWN，不把宣传当实测。
3. 分析C3跳变timestampMin=S0对提前无效gas尝试、due+250ms热路径、clock误差/nonce安全的影响，区分协议拒绝/网络UNKNOWN/30s重复不重发；不给真实发送命令，不说省gas金额已验证。
4. 写<=40行中文报告自己的tree ops/t2/liq/T001/r008-eira-doc-REPORT.md，firstline DONE/BLOCKED，列主证据链接+关键源码commit/line、假设限制/可验证性、推荐规则供另一个资金luna-high评估；记录原始小段合法证据提取文件外置sha。禁止“工具测试通过”只有自述，实际获取失败UNKNOWN。无需写代码或pytest。
5. 提交独立branch SHA、git status和真实命令输出，父会原始抽核。tmp/log/cache仅外置，公网页代码片段小读取，不clone大仓库。
安全绝对：不访问任何send endpoint（含ping/chainId）、不SSH任何机，不触碰~/rh，不读真实APIkey/token/钱包/私钥；INBOX所述key在禁触目录不能解除用户硬线。无交易/资金/feed/websocket/ARMED/LIVE_STOP操作；不删除任何文件/目录/分支、不reset/forcepush、不改共享主树。仅公开docs/primarygithub源码只读，不绕服务limits。模型默认入口须明确gemini-3.8-flash-medium，失败两次才升级。不要停在计划，写可核输出再报告。
