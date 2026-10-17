# T679 T677执行材料最小补齐方案（只准备，不SSH/安装/执行）

接受的范围仍为T677 PERF_ONLY逻辑：tar5df70b637fc3e6fe83dd87af6dcb1a6579fb084ae18fcae027013ebf6bff2dbf、46regular、harness c38762bd78cc55b0f8e3f045e28fa6ab8d7507c62842548e6f52a060691b8a78、37冻结源与T672相同。当前包只含项目源，不宣称独立携带第三方deps。T672/harness/config/policy字节均不改；先使用既有解释器环境，不安装、不vendor新依赖、不建venv。

## 1 依赖来源/版本/SHA与准确解释器证据
准确候选：/home/ubuntu/probe_venv/bin/python3。来源为既有成功smoke CLI原件 `ops/c2/liq/t464-smoke-readonly-complete-inputs-20261016T110531Z/EXACT-COMMANDS.json`，完整文件SHA 046b9b73b0ac75d40512c456857f5e90c7231bee8f8ee507c7d7ee088753e0f3；其只证明历史使用过该绝对路径，不冒当前文件存在或依赖满足。
拟准备一个纯只读deps_probe.py（-B、禁止pycache、socket拒绝、无包管理器），未来另批给t2执行，不在此轮SSH。只核这个固定venv解释器、/usr/bin/python3标准库接收器候选和必要symlink→realpath链，不搜索其它解释器/不fallback。输出sys.executable、realpath、inode/uid/mode、二进制SHA、Python版本/架构；venv符号链接必须如实记录并钉其解析目标，不把正常venv symlink误当regular文件。
先本地对37冻结源作静态import闭包，列出实际所需第三方顶层名（包括已知eth_utils等，完整清单以闭包为准）；未来固定venv内对该有界清单做metadata与受控import验证，记录distribution版本、metadata/RECORD SHA、导入实际__file__/native .so路径和SHA、依赖Requires-Dist递归闭包及实际平台ABI。不得拿Mac的版本/文件SHA冒Linux证据；测试pytest依赖不因包中保留test文件就视为perf运行所需。
read-only probe不得读keys/钱包账本/STOP/日志正文，不安装/下载/写缓存/改变环境配置。任一模块缺失/ABI不符/文件身份漂移/网络尝试，明确NOT_READY并结束，不自动换Python或补包。该未执行probe输出只是将来Linux事实；现在先交源码/精确argv/本地mock负例供根审。
最终EXECUTION-BINDINGS.json钉已采纳包/harness/config/policy、精确解释器路径及Linux probe原件SHA/依赖版本SHA；未采到Linux证据前status=DEPS_UNVERIFIED，不能填PASS或声称Ohio可运行。

## 2 固定目录fail-closed运输/解包
只准备一份标准库receiver，复用已审T657完整验证→dir_fd新目录O_EXCL写入方法，不直接tar -xzf。固定父 `/home/ubuntu/ohio_research`，固定新base `/home/ubuntu/ohio_research/t677-cursor-perf-20261017T003438Z`；receiver先验证原tar280515B/SHA5df70b…和46唯一regular成员全SHA/bytes/集合/无链接无穿越，全部通过才创建base0700与stage0700，再O_EXCL|NOFOLLOW/0600写原包成员。base或stage既有即拒，失败留部分，不删除/覆盖/重试。这样不存在父目录未建却直接mkdir stage的问题。
不创建run-out/sentinel或执行harness；它们属于后续单次性能运行。receiver只新研究包目录，不碰生产日志、钱包/账本/STOP或服务。用/ usr/bin/python3固定标准库接收器路径（实际写法无空格）前也须把其存在证据纳上述Linux probe，不能只用裸python3。
精确transport/stage argv绑定单一原tar/receiver stdin完整SHA。若选一条receiver直接运输+解包，明确其等效于两步，无额外helper占stage目标；若独立helper，必须与stage路径分离，不能自冲突。SSH目标沿既有t2已成功18.188.1.151通路原argv，不猜alias/私钥路径；当前只准备不运行。

## 3 完整命令/测试与交审
最多新增3个代码文件：deps_probe.py、receive_perf_package.py、test_perf_execution_materials.py；其余仅EXECUTION-BINDINGS/IMPORT-CLOSURE/EXACT-ARGV及manifest数据。T672与T677源零改。
专项本地反例：缺dep/错版本或ABI身份/解释器漂移不冒PASS；完整46regular包验证；base/stage已存在/符号链接/穿越/重复/集合或SHA错拒、所有验证先于创建；0网络；缺Linux probe时正式perf启动材料NOT_READY。不重复现有6tests或147MB容量基准。
未来性能argv必须固定 `/home/ubuntu/probe_venv/bin/python3 -B /home/ubuntu/ohio_research/t677-cursor-perf-20261017T003438Z/stage/bundle/perf_cursor.py --mode perf-only --config /home/ubuntu/ohio_research/t677-cursor-perf-20261017T003438Z/stage/bundle/perf-config.json`，并逐项绑定环境/工作目录/包与Linux依赖原件，保持真实C4 profiler。该argv目前仅draft；若实际venv不满足即停，不换解释器/安装。
本轮交给根审的是：这3文件/最小diff与SHA、Linux取证精确argv草案、固定目录receiver与tar引用、PERF运行argv、原始离线测试记录。之后根批准只读取证→补实Linux事实/最终冻结→根审运输与t2自核→另批单次PERF；并非增加用户粘贴门，也不要求提前初始化。任何真实SSH/暂存/性能运行均未获本方案授权。

traffic-monitor按用户本轮事实已到期闭环，不重启/续期，不改fresh磁盘规则，不占本线模型或派排查；c108及其它3监控由Root继续保留。
