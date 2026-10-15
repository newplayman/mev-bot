unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径。仅OUT新file open x/mkdtemp，不删不自动清理，不改任何源码。
T153 observer head局部源反例第二质量轮；medium41672 timeout无交付首次质量失败，升级agy gemini-3.8-flash-high。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-observer-paid-gap-e-20261014T1410Z；OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-local-r2-high-xol2rf_v。0网络/RPC/SSH/key/sign/send/生产操作，不后台，不读旧大日志/全盘扫。最多6次工具调用/读取<=160行源码；5min截止。
只核两个已定位小片段，别研究整observer：gen_c112_base_shadow.py 1729-1758原head读取->catchup_to_head->write_heartbeat->sleep4顺序；1499-1555原write_heartbeat；SHA525444bd2036ed654ed4c2b5586ceb7ade4a036b34c21bd7c2b120bc8a810d58。
优先写并前台运行probe.py：AST提取原run segment (跳过无关outer条件，只保指定顺序)，虚拟time起100，FakeGate rpc_call返回head hex；FakeCatchup只推进时钟(0/5/35秒三个case)，写HB须用原write_heartbeat源码方法或其精确AST head_read_age/data_fresh赋值字段，不用手写同义logic当producer。若原方法要写文件，以内存FakePath.write_text/os.replace stub捕获HB，绝不执行真实overwrite；其余状态初始化为TEST_FIXTURE真实逻辑所需类型，不赋生产证明。记录实际head调用数/last_head_time/HB headage/head_stale/data_fresh/after_sleep时间。network/sign hooks拒，来源和反例都是模拟局部，不能称线上producerPASS。
必须先落source SHA、AST节点line与脚本/实际stdout/exit，再REPORT.md<=25行/RESULT.json；所有判词按测量case与阈值计算，不预写PASS。失败也写清异常和未覆，不只计划。前30秒先落已经实际读出的元数据，防再次空产物timeout。
成本用已定位observer_paid_min.py 7-18常量：所有现付费方法20CU、$0.30/M CU；head硬帽21600/day =>432000CU=$0.1296；getLogs21610、eth_call51790三方法全硬帽合95000req=>1.9M CU/$0.57。实际需求/清算receipt权重支持未知，不能把硬帽与最低方案说成完整需求可行。代码月帽10是对预存10的更严限制，不改成17；批准月预算17仍受预存10/余额<2/50%80%告警，不许改钱码。
结果说明同步catchup时长+sleeps才是head请求间隔，sleep4不等每4s读head；设计候选是在catchup块处理边界调度head刷新，单次RPC耗时未知不能保证4s。getLogs非空最后event块不等链头，空logs不能当新head。
本轮仅局部源proof与硬帽算术，完整恢复需求UNKNOWN；3块/6s/30s LIVE闸不改，生产observer不重启，设计审与付费试跑单独请批。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
