# T292 同一K1补采任务升第二档：codex gpt-6-luna xhigh第1次
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/Delete File/覆盖重建；只新路径追加，测试mkdtemp只建不删。禁止宽ps/args/cmdline/environ、secrets/key/真实钱包/签发/部署/LIVE/STOP/生产锁或账本/服务/节点~/rh/AGENTS。AMD仅/data2 nice10/≤4GiB；本单纯只读数据采集代码，不写交易发送或资金控制代码。无新官方feed、外部RPC或fallback；仅已知SSH d3-111-claude和其127.0.0.1:8547家庭RH归档读。不要派子代理或后台模型；实际交付，不只计划/请确认。
阶梯依据：同任务agy2 high两次不达标：T2837055仅背景等待无ROOT；T29033311模型500流错误后留下不合格脚本。不是安全审批拒绝，不是T289健康暂停。不要修改agy2或换权限绕审批。现按用户v3合法升codex luna xhigh第1次。负结果与未知税可接受。
旧原型只读/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-k1-state-tax-capture-r2-20261015T221939Z/evidence-20261015T221939Z（collector.py/run_collector.sh；AMD同路径/data2/liq-k1-state-tax-capture-r2-20261015T221939Z）。原型不运行/不写，交付新ROOT /data2/liq-k1-collector-luna-xhigh-20261015T222814Z；本地OUT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-k1-collector-luna-xhigh-20261015T222814Z/evidence-20261015T222814Z。
先读旧源码找以下硬缺口，在新源码一次修：
F1 :470把transfer返回true当ZERO_TAX_PROVEN，无sender/recipient前后余额，是假绿；只有有原始前后balance证据的完整模拟或确证代码/storage逻辑才允许零税，成功返回值不证明金额。单eth_call不能跨调用保持状态，不能拿两次独立balanceOf伪后态。支持eth_simulateV1时需同序列before/transfer/after，override只给有证明的真实token balance槽，不得改税逻辑；找不到真实持有人/槽/节点不支持则UNKNOWN，不强制凑0。tax证明绑定token/代码/块/金额/方向/调用者，跨上下文不得复用first-token结论。
F2 :405只slot0/liquidity+3bitmap，没读初始化ticks就COLLECTED_V3，缺状态假完整。解析bitmap窗口内实际initialized tick并采ticks()/liquidityNet，带范围和每slot原SHA；预算外缺窗口明确incomplete。V2校getReserves与slot布局、token0/1/factory/fee证据，不盲套；V4零pool为sentinel，需已证PM/PoolKey/hook/layout，无则UNKNOWN。只针对50请求及已知身份缓存，不扩全链扫描。
F3 :92无限resp.read且HTTP redirect/proxy未禁；只允许固定127.0.0.1:8547 socket与只读method allowlist，禁redirect，忽略代理环境；单响应16MiB/总256MiB软检查点，超即保全明确partial而非解析截断。速度≤5rps，单次collector≤18min停在checkpoint供root续。
F4 :115只存parsedJSON，req/resp SHA原字节丢失；新代码逐条落实际request/response原bytes（可base64明确编码）与SHA/http/逻辑id/字节/时间/错误；无响应记录错误，不伪造rpc成功体作原响应。后续可从已留原bytes独立校SHA。
F5 :507游标open w覆写，恢复不查已请求key；改append-only progress journal，以method+params+固定块引用作请求键，缓存原字节/SHA命中跳过，不重复已完成请求。独占研究OUT锁，reqid跨续跑不重复，原件不删。缺网络响应/错误与完成状态分开，不把已尝试tx都标采齐。
F6 健康T289：syncing非false或headage>30s暂停，只每60s查health；连续2正常恢复；连续异常>15min才终止，首次正常要清连续异常计时，不能从初次pause跨一次正常仍累计15min。UTC和mono/连续计数/游标全部记，缺字段/clock异常UNKNOWN暂停。暂停不是质量失败，不放宽阈值。
实际人口输入 /data2/liq-g2-stageb-20261015T211921Z/out/M3/k1_state_request_list.json SHA101eb4ea0a818316bba3f0917701d160c4413ad0df3cccf4623bb6ab93553187，50笔N−1固定块。9笔无已知池需receipt按Swap topic/emitter/logIndex解析方向/池；不是把所有Transfer emitter当池。已有原缓存SHA可复用，旧原型没有raw不能引用自报数据。
交付顺序：1新collector和wrapper先写实；2有意义mock反例（true但余额短收必须UNKNOWN/非零税、缺tick不complete、原bytesSHA可重建、append-only续跑重复请求0、健康异常→正常1次→异常计时重置、2正常恢复、>15min连续终止、redirect/越界socket拒绝、响应帽）并原stdout/exit；测试不联网，只标准库/本机桩；3在AMD新ROOT做有限真实采集，采raw/state/tax索引+health+RPC ledger。能在18min内完成则交真实50/9/税证分母；不行交实际进度与唯一续跑命令，root核脚本后启动长计算。不得无人管理后台。不要改B/C候选，采齐交现S作者复跑M3。
REPORT≤60行，STATE-INDEX/RECEIPTS-INDEX/TOKEN-TAX-EVIDENCE/RPC-LEDGER/HEALTH/manifest、源码与原命令/stdout/stderr/exit。结论由真实计数生成，不硬编码PASS；n小标DEGENERATE。模型checkpoint20min/本轮最多45min；独审与root只核原件不在root重写工程。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
