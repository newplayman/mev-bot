unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时mkdtemp(dir=OUT)，禁止自动清理。所有文件新路径open x，pycache/TMP仅OUT。
T149新scope：observer真实catchup producer链头读取停更的局部源反例。非送钱代码；agy gemini-3.8-flash-medium。只本机0RPC，不部署，不签发，不读任何key。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-observer-paid-gap-e-20261014T1410Z；OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-catchup-local-proof-gzbcresz。只允许写OUT；source/HB/gap/所有生产全只读。禁止SSH/HTTP/联网/服务启停/后台/全盘扫描/改任何源码。
严格资源限额：最多12次tool调用，读取源码只AST抽取run/catchup_to_head/process_block/write_heartbeat/data_fresh相关函数、paid计费常量至多8函数，总<=400行；不读整仓、不读全部旧长报告。3分钟交付，有未知直接写UNKNOWN，不追工具死循环。
事实源 tools/onchain_research/gen_c112_base_shadow.py SHA525444bd2036ed654ed4c2b5586ceb7ade4a036b34c21bd7c2b120bc8a810d58；source run1728每outer poll取一次head->同步catchup_to_head->HB->sleep4。实际E100s cursor+51，head只3次，headage57.8s；无需推断只有吞吐问题。
必须先交最小proof.py和真实stdout/exit：用原AST片段(保留真实run中的head读取/调用catchup/HB顺序，不手写等价无出处)，virtual gate记录head请求真实调用；局部catchup fixture推进时钟35秒，核producer最后head时间与HB携带head age。不跑完整observer、不修改真钱计费闸。所有mock明确TEST_FIXTURE；无真实网络。若导入重依赖就AST抽取，不超过30秒追import。
交付PROOF.md<=35行、RESULT.json、proof.py/stdout/exit；结论由测量变量推导并保留源file:line。回答：(1)为什么sleep4不是head每4秒保证？(2)哪些实际loop调用边界适合插head刷新/超时检查，调用耗时未知就不能称<=4必达？(3)以既有paid gate权重给额外head<=21600/day成本表达式及其余方法未知项，日1.9M CU/$0.57/月$17、预存$10、余额<$2、50/80告警不改；不能只算最低组合冒称全成本通过。(4)源码getLogs返回lastlog不是完整head，空log不得伪推进head；新鲜度LIVE原3块/6s/30s全保持。方法权重不在本地源就UNKNOWN，不查新HTTP。
该任务不是第三轮budget，也不是完整设计/部署PASS；只给具体head调度源反例用于后续设计审。不要修钱码/生产observer。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
