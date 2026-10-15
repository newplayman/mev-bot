禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录用 tempfile.mkdtemp() 只建不删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

T262=T259同任务第2质量轮，档1/model gemini-3.8-flash/effort high。前驱已退出，源业务cf73独审ACCEPT；本任务只修窗口工具，0 RPC不SSH不读key、不改任何业务码/生产服务。实际写新OUT文件并执行0RPC测试，不只计划。15min截止。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-t262-driver-e20o1b5b OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t262-window-driver-r2-1ax7zipz。
保留原稿 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t259-window-prep-cj7ggq40/window_driver.py 与MANIFEST/tests/mock原件，复制到新OUT再修；原8测试PASS不采，mock绕开了实际live分支。原SPEC /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t259-window-prep-cj7ggq40/SPEC.md 原样适用。root实际0RPC反例 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t261-driver-reject-proof-40qja6ko/RESULT.json：源SHA错+坏ledger时_phase_0_preflight不抛异常，preflight_guard竟PASS，必须翻转为0socket拒。
必须定点修：
1 所有公共请求实际inside existing host_rpc_guard.acquire(endpoint,native_state_path=Path('/tmp/c112_host_rate_limiter.json'),min_interval=1.10,deadline_monotonic=total_deadline)，不绕过原hour2400/锁/暂停。物理间隔在acquire之后临真正urlopen前按last_actual_dispatch补足1.10；记录mono_start/return每请求。start记录前append/fsync attempt，但需区分logical与实际socket，预算含失败。无外层独立空guard，导入失败/未知状态即raise，删standalone PASS fallback。
2 preflight所有source SHA mismatch、缺受保护文件、坏/缺ledger或profile一律raise，不能warn继续。显式stage source_root（新stage/bundle）解析manifest相对路径，sys.path分别加source_root/tools/base_liq/research、tools/base_liq、ops/c2/gen/scheme_a_t234、source_root；禁止生产repo路径fallback。sys.dont_write_bytecode=True。SOURCE签名表只必要依赖，不扫全机。实际 S0保护路径已只读核 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t259-window-prep-cj7ggq40/ROOT-PROTECTED-PATHS-0RPC.json(四原target都存在)，再加已知两pending journal和STOP存在性stat，只读/不删/不改。
3 core._read_ledger严格传真实profile ledger_anchor_seq + ledger_anchor_sha256：原稿无anchor必报错却吞掉，绝不可如此。前后累计paid只用core返回，不把freeCU算钱；paid80CU/day1.9M/$.57/预付7报8含下一笔停/50-80/429原闸不改。坏账前置0socket而非付费开始才报。永久停记录失败也要保现场/UNKNOWN抛错，不吞掉写失败再称成功。
4 HTTP所有400<=code<500(429单独暂停)和CF挑战永久停；429(含200body)停endpoint/原共享pause、不自动换端点续跑；原稿只列403/401/400/404不够。全部永久/429拒留本地DISABLED原证与hostguard记录真实参数；record_ban支持until_epoch，pause_shared_rpc_endpoint支持state_path。任何guard写失败fail closed。禁止真实网络mock测试，必须证acquire被实际进入/ban写函数被调用，不能用mock_mode True硬编码self.criteria为PASS来测live正确性。
5 SafeCaptureOpener原稿resp.read=lambda:body破坏read(size)签名，冻结paid transport会read(MAX_BYTES)而TypeError。返回自有CachedResponse(BytesIO.read(*args)/上下文)并关闭原response；保留真实unmodified response bytes/id/params，响应<=4MiB不无限read。
6 paid_classify使用实际load_drpc_paid_profile+build_paid_rpc(cf73)，不得自己读URLkey。paidcapture_opener保存为self.paid_capture_opener明确引用（frozen router.transport是function没有.urlopen_fn属性）；实际请求完成后从这个对象读取socket RTT，不得fallback到router总延时或默认0。每次paid请求原raw与参数/headers安全字段/dispatch时间必须进CALLS/raw，EIP1898 params真对象requireCanonical:true，无数字fallback，失败立即停(硬cap4含失败)；router等待另列。禁止keyURL写入record或异常字符串。
7 固定manifest/命令：root实际目录 /home/ubuntu/base/c112/observer/readonly-t262-20261015T212300Z，source_root=<该路径>/bundle，输出=<该路径>/out（新路径）；命令 python3 -B <该路径>/window_driver.py --manifest <该路径>/MANIFEST.json；不动态生成另一个run_id。保留54free计划/60cap、paid3有效/4cap、API0、1800s；原expected B/price/49contracts不动。显式User-Agent Mozilla/5.0 简单已实测值，别自改浏览器整串。original protected file首次缺/坏UNKNOWN不填None然后当不变PASS。
8 对正常后台S0可能自然写cache/offset，要先后只读对照并明确driver对这些路径0写，任何变动如实标UNKNOWN/变化不能伪造不变。source/原PID必须同，窗口不能停止原S0。
交：修后window_driver.py/MANIFEST.json/README（源root/唯一命令/边界明确）/SOURCE-SHA/STATIC-SCAN/RESULT；0RPC mock stdout+真实exit。测试调用非mock_mode的preflight/实际public调度函数，通过注入fake opener/guard(原API签名)避免网络；保留原8但不能只测mock_mode分支。
新增最少反例：原root错SHA+坏账→raise/0socket；guard ImportError→raise/0socket；正常public fakeopener显示acquire entered & native/hourreservation，403/418/CF/429各1socket并真实ban调用持久证据、不重试；paidFakeTransport真的执行opener(req).read(4MiB)并从真实wrapper取字节和RTT，含limiter .8s但网络.04s不能误判.8；EIP1898不兼容不fallback；预算第61/paid5之前0socket。全测试socket实际被封锁、产物外置mkdtemp只建不删。
不准写一个完全新大系统；优先在原稿定点接正确现有API。未能全过必须写PARTIAL/精确未完成项，不许第3轮自己修。
