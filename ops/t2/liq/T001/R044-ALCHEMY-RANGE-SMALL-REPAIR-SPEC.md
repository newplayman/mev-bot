unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R044 range原执行档flash-high原预算小返修一次，base fcb37a66，cwd wt-liq-r044-alchemy-range；deadline仍19:38:03.091223Z不延长。根已复跑adversarial4/acceptance21/controller4 PASS，需修两处真实协议缺口，仅代码/fake离线不SSH/RPC/读secret/长跑/删除/reset/Rust。
1 parse_watchlist_addresses实际输入结构是{'_meta':..., 'pair_index':..., 'pools':{poolKey:meta,...},'v3_onchain_fee_venues':...}，现函数遍历顶层导致4个非法地址。只读真实文件/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R044/A/inputs/watchlist.json验证，从pools读取meta.is_v4映射可信manager 0x8366a39cc670b4001a1121b8f6a443a643e40951；普通池20byte地址验证去重，不将32byte V4 poolID当address；支持需要的旧flat fake schema但不fallback全链。实际engine订阅已有valid addresses仍优先尊重订阅筛选，非法过滤必须failclosed，不放大查询全链。
2 真正终点对齐：当前handler在engine断开时只清clients，poller还head查询，runner wait sampler后TERMbridge才重新head作window_end，违反“end同engine900s结束/关闭WS，不含cleanup增长”。在engine日志订阅disconnect/unsubscribe的finally捕获实际close mono_ns，停止本次live poller/不再进新区间、仅经gate bounded取一次冻结chainhead（明确时间戳/误差），保存window_end并且cleanup禁止刷新冻结终点；bootstrap未订阅仍无窗口。异常socket断开也记录error/failclosed，不把误断当正常完成；退出后不持续消耗请求。若poller正在请求cancel有界join，不能向已关闭socket假称delivery。
3 frozen窗口尾余量只能如实按actualhead分母计算；内部缺口/failed range不能忽略。不要为了PASS把end设last_delivered或缩分母，不自行放宽用户A。残余尾missing导致FAIL时仍如实交代码/诊断，根会在真冒烟看数。range ledger还要去重裁窗event IDs，outofwindow事件不能混event分子分母。原acceptance21+控制器等测试全部保持。
4 补真实watchlist(1080pools，V4meta样本)parse测试、不合法地址拒绝；fake engine900缩成几秒、8.8blk/s、关闭后sampler延后2s：window_end冻结不增长、不能继续RPC到cap/不伪造clear tail。输出timestamp与requestcount证明，root可直接复跑。
交新commit/SHA/≤25行报告+实际输出，tracked clean。根验收后直接新run900s/PASS notify再2h，现二进制d343、12rps/12000/100000/429停不变；你只fake离线，禁止自己deploy/runtime。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
