禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory 或 TempDir Drop 自动清理/覆盖重建；产物追加新路径，临时目录 mkdtemp 或 Rust keep()/into_path() 只建不删。先扫描交付脚本与新增diff，机械清理替换后复跑。 执行器禁止宽 ps -ef / ps aux / ps -o args 参数查询及读取 /proc/*/cmdline；只按已知 PID 查 pid/ppid/etime/stat/comm 安全字段；不转写、不搜索、不复制暴露凭据值，不翻执行器会话日志找它，凭据轮换仅用户处理。
三级 codex gpt-6-luna high 资金记账例外，直接执行不再委派。一级23:51Z R2-NEXT 新范围，仅代码/测试/真实历史回放，不签发/钱包/秘密/服务/node~/rh。
新WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r2-next-n4-20261014，branch liq/r2-next-n4-20261014，base5e8efbb6；N1/N2改动待明确commit再合，不编辑其WT/AGENTS/TASKS。
目标：生产日现金输入配置与实际 public config→reader→adapter→durable bridge 入口，真回放一段。不是补造盈利价/事件/外部流；真实V2资料缺失仍UNKNOWN。默认LIVE关，交易EOA与探针EOA分开profile，不用探针当V2成交。
真实PROBE61 golden外置 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/probe-lite-closeout-c2-20261014/closeout.json；顶层 before_stage_a_previous_block_wei=1894334490915195，balance_wei=1868235102377195，gas_fee_sum_wei=26099388538000，cash_bridge_difference_wei 原件核，61 records/nonces257..317、status1、fee=gasUsed*effectiveGasPrice；余额差严格同fee，零值自转账收益0。原schema先读键，不靠报告数字代输入。
完整61canonical receipts在AMD /home/d3/mev-research/liq/probe-join-hour18-20261014/stage-header-bracket-v2/raw_receipts_61.jsonl sha3183b332403b58648a1ad59ee80eee145ed8bfdb1800aae75c24048d12fa9250；headers在同stage查manifest定位，已有原件不新增RPC。原records receipt缺blockHash不能当完整canonical证据。
实际profile source配置manifest/钱包身份/事件覆盖口径/日界，真实读文件回放余额与61费一次计算，重复receipt去重/restart/missing或错canonical原件/账本断档 UNKNOWN。wei闭合可证；USD链上时间价未知须UNKNOWN，不借历史单点proxy冒事件时价，也不得因此丢原生币已证桥。
至少一个原61文件经public production输入入口产生durable bridge正例，拒篡改fee/hash/余额/double count，不单纯测试helper或独立脚本算sum。原始观察两个balance块界不完整则先真实native桥profile输出已证与unknown，禁止伪造所有午夜balance或完整USD日桥。
AMD ssh d3-111-claude nice10/AS4GiB/jobs1/actual总≤8GiB，共享/data/cargo-target-liq-receipt-ingest；Mac禁cargo。测试fixture只建保留。交commit clean、新REPORT-R2-NEXT-N4.md≤20行与source/config before-aftermanifest/原stdout/exit/PID。18min准确deadline派时给。新机dry-run命令先供二级，不实际发送。

执行目录纪律补强（一级V2-V005裁决）：远端stage/日志/产物必须新建唯一目录，先test不存在再mkdir（不用mkdir-p/exist_ok），任一步发现已有路径即停；tar只进入本单确认新建空目录，绝不复用预存stage或覆盖旧脚本。恢复例外仅本条具名文件且原SHA核验，由二级操作，不授予三级恢复他人路径。
