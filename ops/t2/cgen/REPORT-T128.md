[ESCALATE] T128 e58两轮钱码PARTIAL收口：安全反例堵住，1rps合成可发送性失败；下一新scope只设计已派。

时间2026-10-14T22:41:46.700833+00:00。独立agy medium1377于22:36:41 exit0，REPORT/RESULT/实际probe/stdout/exit0存在；root仅核脚本调用与原数据计数，不复跑。
- 实调用冻结真实Sender.s1_recheck方法，虚拟请求间隔≥1s/链2s：旧103→105/cursor100的true lag5被拒，最后latest之后无RPC；SAFETY_COUNTER_CLOSED为该反例范围接受。
- 原JSON重算phase4×latency2共8格，PASS0、因new block L1 fee unknown拒8，余量足够也拒；零间隔control通过。这是合成周期模型，不能称实链100%永远卡死或已有可发送实机正例。
- 原修复保守要求最终头与GPO取价头同hash；3请求跨度≥2s在该模型自然推进1块，即UNKNOWN拒。代码安全保持，功能准入仍BLOCKED，源e58/4564不生产登记；不第三同scope钱码。
- 旧probe两case共HB路径已新每case mkdtemp(dir=OUT)修复，block timestamps和请求start/resp在raw完整。发现新probe两次run会覆盖RESULT.json而非新路径（两套HB路径保留、stdout/RESULT仅最终）；记录产物偏差，下单spec已明确open(x)。未发现删除/生产变更，不抹已证实质。
- 独立报告“readonly前后无任何写入”拒文字：代码允许event记录写只读shadow，不能把无intent/签发写成无全部写入；其身份/opening/readonly附核仅静态LIMITED，不当四验全PASS。
- 已立即派新范围S1-ATOMIC-FINAL-READ-DESIGN：agy medium worker7622/guard7621，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-atomic-final-read-design-ufldkk2q，8min/单槽/只官方文档≤8HTTP，0链RPC/付费/key/生产/钱码/新Codex。
- 设计问：单末次eth_call同EVM块返回number/timestamp/baseFee/GPO及已知pinned祖先BLOCKHASH，是否能保现3/6/30+canonical与fee界；当前块BLOCKHASH=0不得假造hash，onlyOwner健康调用不能直接套Multicall；证据类型替换须一级审，不部署/不改变S1免费1rps。
- 官方Base部署/codehash、接口与msg.sender/GPO出处待核，明确的新scope草案交一级裁决后才研究实现。当前R5原209/300余91，最小/全dry成本UNKNOWN，不reset。
- 一级节流：root仅验收/派活，不长复跑，不新Codex/不醒nevm，≤10停派luna留t2。当前钱码已完成/agy1，不占RH；其余S1前置STATE/P7/manual/241与真实鲜源未齐，LIVE未启用。
证据DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-fresh-final-independent-jtebpbmc/{REPORT.md,RESULT.json,probe_freshness_race.py,probe_freshness_race.stdout,probe_freshness_race.exit,ROOT-RAW-COUNT.json}；e58作者终件quality2-finalhead-20261015原测118+8保留；新设计SPEC/STARTED已实存在。
