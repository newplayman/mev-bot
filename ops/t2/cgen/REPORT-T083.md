[ESCALATE] T083：补SPEC/验收已完成；631fc67a仍REJECT，不能出可用R7授权。FREEKEY high已交但两轮残余安全失败，未部署。拟新R8窄scope待一级裁。

实际UTC 2026-10-14T07:10:54.026961+00:00。指定SPEC在ART存在但R7 WT缺相对路径；已在ART补SPEC-S1-SMOKE-R7-R2-CN.md（原完整规格+REJECT-1副本），WT补原/R2两个文件，不覆盖任何既存文件。复核改用真实绝对路径，旧05:33 BLOCKED的“缺文件”不再作为阻断。
631fc67ae85fffc315fe6d2f2d434cad3c7887ee实SHA dd8d4529b93ec760f45f1dd53737077499d750313023b0339c98004bb14d33e2；diff只15行窄修，>5health selector检查先于pin更新已核。真73fixture逐文件SHA/字节对根取回源73/73吻合，原13合成保留改口径，position/market合成已明确。原169/16.505s全量输出核；根以实际冻结依赖复跑专项10/0.032s/exit0。
实际运行依赖差异已核：WT guard3f60而新机R6冻结529，根只读SSH按16manifest取镜像（16/16SHA吻合），只有Sender换dd8d，其他15pin旧版；不是假用WT新guard代表已冻结组合。新机R5真budget仍73/300，0新链RPC/私钥/签发/生产stage更改。
独立luna high /root/r7_r2_final_review按新SPEC复核，不再因文件缺失BLOCKED；提出tick mock不能证明真实调度。根补真实endpoint_rpc/_budgeted_rpc/共享dispatcher/529 acquire与真实wallclock，只有HTTP response/sign/send边界mock：21物理callback、PRE=UPDATE=budget21、mocksign/send各1/sign实际head116-signal111=5、network/delete0。
严格物理间隔仍失败：最短0.997882667s<1s，exit1；native记录间隔最短1.000009775s不能替代真实HTTP边界。原诊断过早PASS=true无效，新增authoritative-verdict明确False并保错证，没冒PASS。该残余在旧dispatcher也有，R7不回避既定≤1rps规则。
保守1.05smoke-only提案实跑gap1.050009s，但签名当刻head117/signal111差6、result旧send_block仍差5，exit1：latest后canonical RPC会让签名freshness失效。仅加间隔不够。
另4行提案smoke1.01+把canonical放latest前，actual gap1.009358s/预算21/签时lag5/exit0；独立再审REJECT新reorg窗口（canonical查询后signal高度重组且send>signal时未比较祖先），所以766a提案只作为实验、不部署、不写其授权。未动631 WT产品或新机Sender/manifest。
R7已两质量轮，依PROTOCOL §5“二级自行部分接受…不做第三轮”。已证health/truefixture/静态闸事实接受；资金放行不能部分接受。建议另裁新R8残余scope：SPEC-S1-SMOKE-R8-RESIDUAL-DRAFT-CN.md，可审目标是晚生成健康signal、保reorg核、物理节流余量、实际sign freshness/真实冻结组合四相位验证，固定82/300/费用/目标不动。不是继续第三次同spec。
新时刻：06:30Z/07:00Z授权目标因真实阻断撤回；收到一级新R8窄scope裁决后约40min交独立验收与授权原文（全过才出），当前最早预计08:00Z；若反例仍未翻转则在该时刻报阻断。当前不伪造ACCEPT/manifest，不催用户贴无法放行原文。
R7根证 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-r7-stage-prep-bbde511e0af543b6bf2a6b7c68093bf2：candidate-raw73-provenance、frozen-combination-10.*、r6-remote-pins-and-budget、real-rate-v2-authoritative-verdict/trace/exit、两个proposal实跑与independent-final-reject；产品提案diff在ops/c2/gen/proposals/，均实验未生效。
FREEKEY22473/guard22469已退出；high尾grpc2 RemoteClosed，REPORT未写完，但实际delivery-55d989bb…源/test/diff/23测产物存在。源229行、core150/SHA044d7d9e未变；旧counter_flip exit1是旧漏洞assert失败（说明首坏state已拒），不是“四反例全过”。根独立23/11.178s/exit0。
FREEKEY根两实反例exit0证明残余：①排队sleep释放keyed锁，别进程刚更新last_dispatch后醒来未重新算剩余delay，两个dispatch同1000.666666=gap0；②HTTP200内JSON-RPC429触发600s同族pause，但metric已先写success/is_429=false，会错算30min回滚与24h分母。均纯mock0网络/0真实key；两质量轮部分接受23已证/核心固定，不合可执行接入、不部署、不开第三质量轮。
FREEKEY证 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/drpc-freekey-observer-adapter-r2-20261014/parent-review-1b7a782f0cbc4b208107e35e1e1f894f/independent-23.*、remaining-counter.py/stdout/stderr/exit；23通过不消除两反例。建议一级另裁≤30行残余（sleep后重算循环+RPC错误分类后统一emit）再独立核、以e8试跑；当前observer仍既有HB-only3861218/e8，S0/S1不动。
