unattended, do not ask Proceed.
你是三级 R011A 文档执行器，用简体中文交付。本次仅公开文档研究，不建立 feed、WebSocket、gRPC 或 RPC 连接；普通 HTTPS 获取公开文档允许。不得 SSH，不读环境凭据、钱包、任何 ~/rh 文件，不签名/交易/启动服务，不删除文件目录，不改其他分支。临时原始响应、缓存仅外置盘 TMPDIR 或本 worktree。只在本 worktree 新建本任务文件；git add 指名文件并英文 commit。

用户 INBOX R011A：阅读 BlockRazor 的 Robinhood Sequencer Feed 文档，以及 EIRA 文档中的 Pulse gRPC、Transaction feed、Nitro and sequencer feeds 章节。列出接入方式、免费额度与价格、宣称的延迟、连接数限制、是否需要 IP 白名单。绝不连接这些 feed 服务。

从 BlockRazor 官方文档 https://docs.blockrazor.io/ 与 EIRA https://eiranodes.dev/docs 查找具体相关页；只以 primary 文档为依据。逐页保存实际获取的响应 body（原文件不能删除）、UTC、原 URL、HTTP status、bytes、SHA256 到 ops/t2/liq/T001/r011-feed-doc-raw/manifest.json。若文档导航嵌入 JS，保留实际 primary html/json 并标证据字段；不得造不存在路径或报告已抓到但未落盘。获取失败如实 UNKNOWN，不把其它链套餐套入 RH。Provider 宣称 latency 和实测必须明确区分，本任务无实测。

交付 ops/t2/liq/T001/r011-feed-doc-REPORT.md，首行 [DONE] 或 [BLOCKED]，≤40行，包含对照表：RH适用性、接入方式、免费/付费报价、宣称 latency、连接数/IP白名单、具体 primary URL 与证据 body/段落。缺失值 UNKNOWN，套餐条件/报价日期写清。说明对当前禁 feed 窗口的影响：仅评估，尚无测量/上线放行。无需笼统推荐，不写 feed 连接命令。

可另存小验证日志，实际核原始 body SHA、git status、HEAD；交付 summary 说明 commit、报告/manifest 路径、任何 UNKNOWN。不要使用编造模拟来源，也不要从搜索摘要当 primary 证据。预算 ≤35分钟，不无限爬取；只完成 A，不写 B/C代码、不动当前 C2/L2。
