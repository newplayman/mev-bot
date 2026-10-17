# T669 T1K明确批准：最小RE2 hex兼容修复，仅离线
新gpt-6-luna/high，不带旧大作者上下文。你的ROOT/OUT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t669-re2-hex-minimal-offline-luna-high-20261017T001243Z/evidence，TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t669-re2-hex-minimal-offline-luna-high-20261017T001243Z/tmp。旧已采纳T653源ROOT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t653-t640-three-patches-luna-high-fresh-20261016T232749Z/evidence；T655已审自包含包/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t655-t653-selfcontained-distribution-prepare-luna-high-20261016T234054Z/evidence/package.tar.gz（225dae434056f3a1533f8218184b5ece97e257a78946e2dd9d87b3f1947e76d6/62310B）仅用作自包含原inputs/旧index/5请求基线。

## 实际故障原件（不能说已证存储容量不足）
实际一次历史诊断在T668：工作树ops/c2/liq/t668-corrected-approved-parent-create-and-five-once-20261017T000609Z/originals/raw/responses/5690-6313-debug_traceCall.json。根T1K00:10:52Z亲核响应ffb63177…/26011B；frames0/events160全为RE2拒绝^0x[0-9a-f]{2440}$，不是已证正常storage事件太多。对应原request在相邻requests目录，SHAfedb1292128e5ca49962975d17b4ccf9998fbedbd9ed3da8ccdae607c5836a10。真实carry63行/31attempt/logical6313/raw5690/payload3903488，文件SHA c32755023d701b14c07a53ee0275d20c9b7205ebf7963e7fbac1e0c82f88143f；第5未发，余1仍未分配。旧失败/许可/原件完全保留，不复用旧批准、不改carry/frozen-start/caps/计数，不新增配额。你当前不执行RPC，不做任何SSH/远程操作。

## 仅最小hex兼容补丁
旧token_storage_tracer.js SHA6334bc5c96203aba93313558c1680b9a3474ed76a7907dada7d39e7a02fa140f，hex函数旧new RegExp('^0x[0-9a-f]{'+bytes*2+'}$')触及RE2大重复计数。新ROOT只改显式长度检查+固定字符正则，避免任何随bytecount构造的大重复数；保持0x前缀/lowercase/精确偶长度/原非法输入拒，0 bytes/20/32/64及1536上限语义不变。不能放宽原hex/buffer/长度/输入1536/事件160/88000保留预算/128KiB envelope/5s帽，不能更改VM观测、同次getOutput、frame/caller/DELEGATE/rollback/slotUNKNOWN等其它逻辑。三源码只复制：tracer.js、remaining5_reader.py（1d8b05be…原字节不改）、test_remaining5.py（003accdb…基线定向加测）。不重写框架，不新增新reader运行入口/依赖。

## 专项测试，不能只靠V8大重复也接受
用现有Go regexp或可用RE2实测；不可安装/下载依赖。若使用go，GOTOOLCHAIN=local/GOPROXY=off/GOSUMDB=off、构建缓存TMP均外置；可将明确列出的Go测试helper作为唯一额外测试源码，报告不能隐藏生成代码。若本机没有Go/RE2，允许原真实错误fixture +明确原模式/新固定模式/边界测试，须标未实跑RE2、用实际错误fixture，不冒NodeV8等价。尽量沿既有原3源/测试，额外helper必要时列清文件与SHA，不超3个实际修改/新增源测试文件。
必测1220B(2440hex)、1348B、1536B；每个短一byte/长一byte/非法hex/前缀/非ASCII/大小写，缓冲实际长度和要求长度不符拒。原实际失败response为只读fixture纳入，说明旧正则RE2报错与新显式长度表达消除此语法路径，不称这已证明链上税/slot完整性。可以跑必要同次balanceOf/61帧原测试防误改，但不无故重跑所有旧材料和基准。只内存/离线，阻断socket；不调用真实HTTPTransport/CLI --run。

## 精确新body与冻结交付
从新ROOT的真实reader.load_plan()/expected_requests离线派生五条完整body。需要T640原INDEX/五旧body/inputs按原SHA复制进新ROOT，显式unset T653_FIXTURE_ROOT，不依Mac fixture env伪新source。只tracer导致6313变化，原tx2569B、calldata670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9、owner/EXEC/value/N90211074/N_hash1e72fa…/minProfit36598387595494/timeout5s/无override均不变；四其它body应全同。新6313完整bytes/SHA与新contract canonicalSHA单列，只UNAPPROVED，不生成true许可，不按旧3dd许可运行。生成request不能被误称未来run可执行：reader仍锁旧27起点，而现carry31不改，未来若有新诊断由T1另裁。
报告原新源SHA/最小diff、原失败响应SHA、测试命令stdout/stderr/rc、RE2真实实现来源或不可用边界、完整新请求/SHA、原参数不变证据、APPROVAL-CONTRACT-UNAPPROVED及manifest。仅COMPONENT_PENDING_REVIEW；作者不自独审。你退出后另由新sol独审逐SHA/必要抽测，不现在找子代理。不git/TASKS/主仓修改，所有产物新OUT，旧原件不删改。工具每次<=200行/12KB。
