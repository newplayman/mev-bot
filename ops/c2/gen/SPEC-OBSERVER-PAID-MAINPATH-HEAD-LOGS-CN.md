unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
一级11:10执行器纠偏，明确派你 agy gemini-3.8-flash-high；新OUT唯一产物，仅该OUT写入。只读源/交付，不改源/测试/branch/生产，不SSH/RPC/HTTP/key/sign/send，不spawn后台、不管理生产PID、不git提交。每case<=60秒/内存300MiB，前台脚本实际stdout/exit，先AST/rg防删。任何钱包keyfixture内容不得打印。最终未commit不可冒终验PASS，草稿发现写PRE_REVIEW；root后续提供finalSHA再执行最终验收，11:35交本轮结果。
一级12:41Z已批：head/getLogs付费+批量，receipt只取清算；先全成本CU/day<=1.9M且$0.57，闸告警不变；root等R10原文或转lite后部署，链头-20/gapD/10min，不提前服务操作。
执行器codex gpt-6-luna high，计费闸/部署代码例外，managed /root/observer_paid_mainpath_code，OS PID N/A。只新独立WT代码/离线测试，不SSH/RPC/HTTP数据请求/key/sign/send/资金/生产，测试前台，max300MiB(更重请报root，不自行换机)。其他AGY只读审查另派。
独立基线d16a62e1bc54834b204f4b861188dd3aa1a4de1f，自/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-observer-paid-drpc-10usd-20261014T1057Z；新OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-mainpath-code-20261014T1241Z。原源码afa07f31/core25fb7b4b/transportc01db822；原CU账锚514行/e605f2b9及新增收费尾不可reset。
新官方价格已实核： https://drpc.org/docs/pricing/compute-units 全网络付费eth_call/eth_blockNumber/eth_getLogs/eth_getBlockReceipts都是20CU，$0.30/1M； https://drpc.org/docs/base-api/eventlogs getLogs付费支持。旧head10/logs60-75不采用，新所有允许方法必须20计费（不能少计）。不要依旧diagnosis猜CU。
PAID-MIN core<=150行，只追加发出即记/坏行缺账failclosed/stricttrue+provider+proofsha/先过闸再keyfile。paid仅新增eth_blockNumber/eth_getLogs，eth_call原留；禁止资金method/key2/ethgetReceipts付费扩scope；API传统一方法但strict白名单。caps3.4/1.4、公付drpc族pause/429分类后emit、sharedlock醒后再验、原50/80alert/00:05 secondbook/日1.9M/.57/月17本月10/余额<=2停保留。
Observer日志小批range（2-20/adaptive），原Morpho topic/address过滤、顺序/hash/tx+logindex校验/去重、每块或成功窗口才能推进cursor，不把UNKNOWN当无事件；非清算不抓receipt、清算仍实proof；HB10s/source不删，输出schema/原gaps/--no-key2不漂。全成本含head、日志、每块MC、价call、bootstrap/30min refresh/失败重试/额外calls；poll4s下1.728M/$0.5184只是基线，还必须加入有界额外后<=1.9M。未知上限即BLOCKED，不证明部署PASS。
做原付费21套+observer/deploy总45适合checks；必要新增空块/普通/清算/批漏/重复/reorg/限流/坏账/proof/伪布尔/头误按10CU/日月余额上界等能翻转的反例，保各stdout/exit，AST0禁删，代码commit只自己文件。ROOT-REVIEW.md/full-cost-model.json/REPORT<100行，数值动态算，不预写通过；14:00Z，先快给WT和全成本model。部署仅root按一级条件，money发送不属于本任务。
