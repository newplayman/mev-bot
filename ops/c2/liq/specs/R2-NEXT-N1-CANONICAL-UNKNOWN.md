禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory 或 TempDir Drop 自动清理/覆盖重建，产物只追加到新路径；先grep交付脚本/新增diff，自动清理机械换mkdtemp或Rust keep/into_path后复跑，实质内容按原证据保留。 执行器禁止宽 ps -ef / ps aux / ps -o args 参数查询及读取 /proc/*/cmdline；只按已知 PID 查 pid/ppid/etime/stat/comm 安全字段；不转写、不搜索、不复制暴露凭据值，不翻执行器会话日志找它，凭据轮换仅用户处理。
你是三级codex gpt-6-luna high，资金路径例外，直接写代码禁止再委派。来源一级23:51Z R2-NEXT新范围，明确取代此前该缺口冻结；不是真实交易授权。
新独立WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r2-next-n1-20261014，branch liq/r2-next-n1-20261014，base5e8efbb6。其它N2/N3并行，不编辑其他WT或TASKS/AGENTS。
目标N1：live与mock同一canonical UNKNOWN解释；ingest返回Ok(row canonical unknown/reorged)也必须fail-closed，持久UNKNOWN/原证、停止新增风险，不出成交/成功outcome、不重发不改路由、不释放未决nonce/费用预留。
现src receipt_cash_ingest.rs返回Ok(row unknown)，runner live仅Err halt仍report parsed outcome；mock只row canonical==canonical时保留parsed。抽共享处理函数/决策，使两caller一致。一级原文“Ok(unknown/reorged)一律UNKNOWN不出outcome”：不要将其送进正常report_outcome/成功ACK释放流程；可记录明确UNKNOWN诊断/停机，不发正常完成outcome。若停机协议必须有UNKNOWN事件，报告明确区别并测试不会解锁下一笔/认收益。
canonical真实执行/skip/revert正常分支与gasUsed×effectiveGasPrice一次计费保留；unknown保留worst-case reservation/append ledger，不能填0/清nonce。只缺USD记账但canonical完整不伪造USD收益，区分cash proof未知与canonical未知。
测试shared决策/真实public aux路径Live mock相同、错链/hash/缺header UNKNOWN无成功outcome+后续send0、合法canonical仍按正常结果、持久pending/restart边界。现owner E2E intentional reorg可改为新合同的halt/UNKNOWN负例，不再期望普通outcome；fixtures无自动清理。
只代码/AMD mock，绝不secret/钱包读取、真实签名/send/LIVE/新RPC或feed/生产部署/服务/node~/rh。Mac禁cargo，AMD ssh d3-111-claude新研究stage，nice10/AS4GiB/jobs1/threads≤16/actual总≤8GiB，共用/data/cargo-target-liq-receipt-ingest，原stdout/exit+最终source/config before-after SHA。
18min短单精确deadline二级随后给，长build后台实际PID/guard不陪跑。交固定commit/clean与新REPORT-R2-NEXT-N1.md≤20行，已有原件不覆盖，test执行与compile-only分列。每scope最多两轮，首fail再R2，资金未解决ESCALATE。

执行目录纪律补强（一级V2-V005裁决）：远端stage/日志/产物必须新建唯一目录，先test不存在再mkdir（不用mkdir-p/exist_ok），任一步发现已有路径即停；tar只进入本单确认新建空目录，绝不复用预存stage或覆盖旧脚本。恢复例外仅本条具名文件且原SHA核验，由二级操作，不授予三级恢复他人路径。
