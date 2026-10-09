[DONE] T-006 b5c03d6aa9cb26ca823a12be9be17269ce890944 节点补探本轮完成，新增28 OK，剩余57键明确列出

19:41Z INBOX批准已按具体脚本执行，节点exit0；新缓存1471条（旧1443+新增28），只产出到20261008b staging。二级独立验收exit0，旧键/记录/时间戳/slots均零差异；本轮仍有57键未补齐，不将UNKNOWN当零税。T005 852b579b节点闸门已完成且一级已收到，独立复审另由t2-p4执行；blockfinal冲突合同见REPORT-T005。

本 tmux 用户最新授权已落实：**自建 RPC 不再固定限 5 rps**。新 runner 默认单请求串行、无固定请求间隔，可选 `--rate-limit`；保留逐请求节点健康护栏与 P4_WINDOW。请求总数 500 与 1800 秒 deadline 是本轮试探预算，不是 rps 限制。协议末节并行多任务已核，TASKS 已维护；T005 节点闸门与本任务实现并行，自提兼容性合同与本任务只读复核分别交付。

## 失败键对账与根因边界

`T006-logs/OFFLINE_ROOT_CAUSE_CN.md`、`failure-code-group-statistics.json`、`offline-validation.log`：85 键 / 48 token / 18 个代码长度+hash组；82 SLOT 失败涉及 47 token（46有代码+零地址1），另外3 TAX失败属于1个有代码token，互不重叠；合计47个有代码token。

82 SLOT键每键25次RPC尝试，共2050次；不代表25次均有有效响应，旧探针会跳过错误/缺result。现存归档只能证明未取得匹配sentinel，不能确定代理/rebasing/余额布局类型。44字节同hash组30token/46键只是观测分组。3 TAX键共7次尝试，旧日志未保留原始逐请求错误。原生零地址不会继续做ERC20余额槽试探；其失败键仍明确保留。

## 实现与实际验证

基线 `5b4e7a6ecc591a353f28d6c408e29e4eaf3aac45`；提交 **`b5c03d6aa9cb26ca823a12be9be17269ce890944`**，3文件、473 insertions / 6 deletions：

- `tools/node_readonly_rpc_client.py`：向后兼容新增 None（无固定间隔）、严格参数的 `debug_traceCall` 和本地 pre-send 健康回调；原API默认10rps仍可配置，没有新增固定5rps。禁止远端/凭据/代理/redirect/写方法保持。
- `tools/run_probe_trace_slots.py`：固定source/failure/bytecode哈希、旧1443条全OK/带timestamp；固定blockHash+requireCanonical trace，区分code/storage上下文；仅根token storage SLOAD raw key成为候选，最多8个/代币、双sentinel确认。malformed/CREATE/截断/无SLOAD为UNKNOWN，不使用已采集部分候选。raw key仅本轮stateDiff，不伪造整数slot或写旧slots。实际tax simulation复用原函数、金额/recipient/rule和sent>0判定；失败不缓存，旧记录/slots逐条保持，原时间不续写。
- `tools/test_run_probe_trace_slots.py`：离线HTTP/trace/override/缓存/健康/边界回归。只用随机loopback端口，无真实节点/RPC/交易。

scanner、cache、ExecSim、S5四模块与基线逐字节相同，父级实际比较通过；提交存在/clean/差异证据 `parent-source-final-check.log`，远端同SHA见 `parent-push-final-state.log`。

| 真实命令/核验 | 结果 | T006-logs/证据 |
|---|---|---|
| 三级 `python3 -m unittest tools.test_run_probe_trace_slots -v` | exit0；13/13 | focused-final-attempt2.log |
| 三级原 `python3 -m unittest tools.test_s5_node_probe -v` | exit0；11/11 | s5-regression-final.log |
| 二级独立同两组命令复跑 | 两命令exit0；13/13 + 11/11 | parent-focused-final.log、parent-s5-regression-final.log、parent-test-exits.json |
| 实际T004输入hash/数量检查 | exit0；1443全OK/timestamped、85失败键/48token | input-validation-final.log；父级另实际复算三个hash |
| 新CLI dry-run | exit0；attempts=0 | dry-run-final.log |
| 新节点脚本sh -n / 未批guard | syntax PASS；未批实际exit2，SSH未到达 | PREPARE_AND_RUN_NODE_T006_APPROVAL.sh、node-approval-guard.log |
| 独立只读实施复核 | 固定提交clean，无本地阻塞项 | INDEPENDENT_IMPLEMENT_REVIEW_CN.md |

所有测试TMPDIR与日志外置，Python不写主盘构建缓存；worker曾显式py_compile产生外置WT的ignored pyc，未删除、未提交或归档。首轮新增截断保护暴露两个人造fixture不完整，实际失败日志 `focused-final.log` 保留，修正fixture后另存成功日志。实现曾在pre-send锁内刷新head并在head初始化前检查，被父级发现后改为锁外wrapper和正确startup；真实loopback测试覆盖startup与强制到期refresh四次请求、无自锁。错误或截断trace即使含早先SLOAD也只发送trace，不发送override；健康失败/P4检查均在HTTP前阻断。

执行前复核/测试边界（历史）：当时尚未验证目标节点debug_traceCall/EIP-1898/实际新增数量；本轮真实结果见末节。没有把离线mock当成真实税测量。CU字段只作原客户端兼容估算，不是实测账单/节点CPU费用。

## 原批准包（19:41Z已批准并执行，以下保留审查内容）

原申请 `T006-logs/PREPARE_AND_RUN_NODE_T006_APPROVAL.sh` 的两阶段动作（现已批准并执行）：

1. 创建新的 **`/data/taxcache_staging/20261008b/`**，上传源码包并校验SHA，再nice19不覆盖解包。目录若存在则失败；不得覆盖20261008a。
2. 主代理执行确定性补探脚本，Python沿用T004已验证解释器；新输出仅 **`/data/taxcache_staging/20261008b/trace-slots/`**，stdout仅新staging的trace-probe.log。source cache和失败输入/bytecode只读引用20261008a既有产物，启动逐项hash检查。仅读取debug_traceCall、eth_call的临时state override及健康/身份信息；无真实交易/资金/钱包/签名/bridge lease/arm/sequencer。

源码包 `node-source-b5c03d6a.tar`：**SHA256 `f77b6c20003a45f57a511bb532ae8840db43e0549df54baace6d33b62c70ac4c`**，25,026,560 bytes、596 entries、src/前缀；取exact提交tools/contracts/bytecode，三个修改文件与git SHA逐字节核对一致。manifest `source-package.json`；不含ignored pyc，不读取/归档用户或节点密钥。

只读基线输入：

| 输入 | 节点路径/哈希 |
|---|---|
| 1443 OK source cache | `/data/taxcache_staging/20261008a/rh_tax_probe_cache.engine.20261008a.json`；`c61f0dde1338f156744304105bf8064b9a99e17ad74196a52d5468c409ce36b9` |
| 85 failed keys | `/data/taxcache_staging/20261008a/validation/failed-key-details.json`；`99534b3c20f70037a9acc383f7ab5f8620e673a0f584f756db5b849fbad70681` |
| ExecSimArb bytecode | `/data/taxcache_staging/20261008a/bytecode/ExecSimArb.bin-runtime.hex`；`e04e2e37c46d91ce73d53e223d26fba9a351e6774c9b8431aa1a2e1b7c8847b0` |

参数已写入完整脚本：loopback8547、无固定rate参数、cap500（计入health RPC）、timeout15s、总deadline1800s、nice19。每次请求检查P4_WINDOW；启动标记已存在直接exit75不发RPC，标记读取异常或运行中出现不会继续发送。健康固定阈值：load/CPU>1.5、MemAvailable<2GiB、staging free<5GiB、head age>30s或观测不可用均停止；head刷新在transport锁外。

执行后父级核新OK/未解决/未处理键、旧1443记录与slots语义0差异、TTL最早expiry与新cacheSHA；失败/无trace/SLOAD不匹配保持UNKNOWN，不变成零税。状态复制只延用旧timestamp，旧缓存expiry不会被延长。若节点trace不支持或健康停止，保留checkpoint/原始错误证据并继续不依赖该能力的分析。

申请依据：ROLE_CN.md「节点上除上述只读闸门外的任何命令」及协议节点写操作需一级批准；新RPC速率授权已生效，**本申请是新节点源码准备/补探，不是再次申请取消5rps**。T005的19:09批复仅涵盖hotpath/gate_852b579b，不能借用于本新staging任务。原申请时尚未执行，现已按批准执行；不碰~/rh、rhlive、nitro、P4进程或生产部署，不改P4标记。

自提 T-006-V 已交付并由父级独立复跑9/9，exit0（parent-validator-tests.log）。验收器实际核新节点cache得到VALID_PARTIAL、exit0；合成正反例与早期失败日志均保留，未改固定源码包。


## 19:41Z 批复后的真实执行与独立验收（2026-10-07 19:45Z）

执行命令为 `T006_NODE_PROBE_APPROVED=1 sh T006-logs/PREPARE_AND_RUN_NODE_T006_APPROVAL.sh`；实际 `source.tar: OK`、`T006_TRACE_PROBE_EXIT=0`，外层exit0，见 `node-approved-trace-run.log`。新目录独占创建、源包不覆盖解包；nice19，未操作生产进程、P4标记或部署目录。仅读本轮批准的8547端点。

- 本轮108次RPC（含chain/head），47个非零token均trace；状态COMPLETE_WITH_FAILURES，stop_reason=null，未触500请求/1800秒预算。108次逐请求健康观测最大load/CPU 0.03522，最低MemAvailable 31,538,458,624 bytes、最低staging free 801,963,659,264 bytes；健康/P4_WINDOW护栏未触发。没有推断其间P4进程状态。
- 14个token trace解析OK、候选通过双sentinel；其中13token的28键税测量成功，V2_PAIR 2、V3_POOL 13、V4_POOLMANAGER 13，全部实际deficit_bps=0.0。新增timestamps为2026-10-07T19:44:02.340410+00:00至19:44:02.451177+00:00；这是该固定块的模拟观测，不是实际交易。
- 33token trace解析UNKNOWN：32 call-target-malformed、1 sload-key-malformed。解析器固定要求64hex栈字，可能与节点短hex表示不兼容；本轮未保存原始完整trace，**该猜测尚未验证**，不能称代币合约本身malformed或确定proxy/rebasing类型。没有使用UNKNOWN已采的部分候选做override。
- 另1个trace/candidate有效token（0x88ad8ddf1e3898412146a534538d418c6f8a9062）的3键实际TRANSFER_FAILED，RPC code3，未写cache。失败与余额查询可通过并不矛盾；transfer限制/实现原因仍UNKNOWN。
- 剩余57键 = 53 trace解析UNKNOWN键 + 3 TAX_PROBE_FAILED + 1零地址/native跳过。逐键证据在 `parent-actual-cache-validation.json` 的unprocessed_failure_details，分组/根因报告见 `ACTUAL_TRACE_ROOT_CAUSE_CN.md`。没有另发未批补探或改已固定源码。

实际候选缓存：`/data/taxcache_staging/20261008b/trace-slots/rh_tax_probe_cache.engine.20261008b.json`，**SHA256 ace2664dd07fea074e8bb39157c294de62f79a05f15b059b061a6ad81c482e39**，1471 OK。节点与下载的cache/probelog/checkpoint三项SHA全部一致（node-output-sha256.log、parent-node-output-checks.json）。首次scp尝试花括号路径被SFTP按字面拒绝，未影响节点产物；改为三个明确路径下载成功，未重发探针。

父级独立 `python3 -B VALIDATE_STAGED_CACHE.py --new-cache <下载cache> --probelog <下载probelog>` 实际exit0：VALID_PARTIAL、violations=[]、旧1443键零丢失、旧记录/时间戳零变化、slots零变化，全部28新增来自原85失败coverage且有probelog成功证据。最早过期仍为 **2026-10-08T18:10:28.472655Z**；TTL86400秒，旧记录未续期，本轮结束expired0。详见parent-actual-cache-validation.json。

本轮交付已扩大可用键覆盖并明确未解项；不声称85键全修复。下一步若继续33token栈格式兼容与3transfer失败细查，需先取得真实最小trace诊断，再固定修正源码及新的不覆盖目录/预算；本报告没有请求部署或P4放行。20261008a/b均仅staging，部署决定仍由一级与用户负责。

最终根因分组由三级实算并由二级独立重跑同分析器，exit0、JSON逐项相同（parent-actual-trace-analysis.log/json）。本轮源码用固定blockHash，但probelog未保存该hash，无法给出归档中的具体区块身份；此证据限制与未保存UNKNOWN原始trace一并保留。旧代码分组来自18:26Z，不能冒充本轮实时类型证据。当前无待批节点动作。
