禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录用 tempfile.mkdtemp() 只建不删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

T254：按一级明确授权，实际采集30批准市场 vault/aggregator/单scale 原始证据；档1/第1次 gemini-3.8-flash 原生effort high。不要仅写计划，20min内交实际raw，不能完成保留部分+精确阻断。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-t254-collector-6v1w45gr；OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t254-thirty-raw-collector-o7y730im；源95d456a18只读，禁止改生产源码/服务/钱包/nonce/feed；不签不发、不读任何钱包key。只写OUT和新唯一远端采集目录，允许既有付费RPC helper正常记CU账与共享429暂停；不清理、不覆盖、不重置账。
输入真实批准注册表 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t252-pending-input-0_pxm3w7/collateral_registry.json SHA588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6。仅 s1_eligible is True AND review_status approved 的30，别取first30。registry getter旧值是定位参考，必须新取原始返回，不伪装旧raw。
目标新机 ubuntu@18.188.1.151，ssh -i /Users/bendu/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10；这是实盘机独立有界轻采集，生产 observer 保持停，S0/S1/钱包零操作。只按白名单具体文件读取，不广扫机器。
建议使用付费 eth_call 已有 frozen DrpcFreeKeyedRouter + observer_paid_min 原样，通过文件引用读取RPC key（只helper能读，不可自行cat/复制/打印URL）。远端模块目录 /home/ubuntu/base/c112/observer/modules/observer-explicit-ua-20261015T1328Z-r1，库中若另有tools/onchain_research按实际 import路径补齐。原profile /home/ubuntu/base/c112/observer/profiles/observer-paid-drpc-10usd-20261014T1057Z-root-initfix-73886b60/profile.json，provider drpc_paid。ledger=/home/ubuntu/base/c112/observer/ledger/7dc1cd6c-58f9-42ca-a59a-9b3d597e1b26/ledger.jsonl；原seq1109/11900CU/$0.00357。profile proof/anchor/key_path保留，不允许new empty ledger。DrpcFreeKeyedRouter.call_rpc 内部使用现有core.call_paid，所有尝试先记20CU。method只eth_blockNumber/eth_call（不能增加paid getCode/header方法）。核helper/profile SHA；全serial，实际HTTP发出≥1.05s，显式Mozilla/5.0 UA。
准许付费次数上限600（最多12000CU/$0.0036），20min；日<=1.9MCU/$0.57、预付累计>=7美元报二级、>=8美元含下一笔即停；50/80%告警、损坏账disabled、共享429族暂停保留。HTTP429或200body429第一次即全局停；403首次停不重试，不换端点绕闸。不打印异常URL/请求repr；仅安全alias、类型、状态码。
先写collector并做本地 mock 3例（成功raw字节/429停止/403不重试）+静态防删/密钥输出扫描，留输出；再实际前台运行受限collector（不扔后台退出），完整记录SSH exit。可注入 urlopen_fn wrapper 捕获真实response.read()字节，再交既有helper解析计账；不得重造JSONRPC raw，保留id/params/HTTP状态/真实原始bytes/SHA/物理时间/alias。远端新目录 /home/ubuntu/base/c112/observer/collection-t254-<唯一时间串>，脚本与raw均用新名字，结束同步新raw到OUT。不得复制RPC key到本地。
采集：先paid head选固定B=head-1；保存真实head响应，所有immutable/getter/feed/vault/price都按hex(B) eth_call pin。从源码scheme_a_registry.py读取真实ABI：4feeds/2vault/2sample/SCALE_FACTOR() 0xce4b5bbe/price()；绝不用SCALE_FACTOR_1/2。非零feed再取aggregator()与latestAnswer；非零vault取convertToAssets(sample)。相同B同to/data去重但每市场有原证映射。零feed/vault不请求零地址；调用revert/不支持记UNKNOWN，禁止造常量或宣称全PASS。
本任务先取原始返回，不要求凭空构造fix1完整准入manifest。若需要block hash但无已获准免费guard可复用，明记UNKNOWN留后续验证，不绕过付费method白名单/共享小时闸；不把metadata当raw。可以输出点状ABI字段清单+raw绝对路径/SHA，再由冻结fix1判定。latestAnswer≠latestRoundData，陈旧/轮次未查明确局限。
产物：collector.py、MOCK.stdout/exit、SOURCE-SHA.json、30市场MARKETS.json（真实字段/raw引用/缺项逐市场）、CALLS.jsonl每次物理尝试原bytespath/hash/id/方法/params/状态/时间（无URL）、COST.json真实前后seq/CU/$差/是否完成，REPORT.md如实写完整/部分/失败和未完成项。结论只能由实际数值生成。不要碰作者主WT，不提交业务码。
