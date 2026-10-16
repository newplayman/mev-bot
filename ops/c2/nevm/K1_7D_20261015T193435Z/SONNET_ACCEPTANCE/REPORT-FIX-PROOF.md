# K1-7D Sonnet 接续：修复与碰撞样本证明（22:57Z 写入，距接手 <20 分钟）

## 根因（确定性，已复现）
旧 queue.route_simulate 把旧来源 ledger 的 seq 直接当作新 OUT 的 resp/<seq>.json 读取。
10/08 的 K1 行来自 luna2 命名空间；新 OUT(luna-pause-resume) 的同号 seq 是别的请求。
复现：tx 0x02fc9132…2617 的 seq_receipt=1185：
- luna2 ledger 1185 = eth_getTransactionReceipt(该 tx)，raw SHA 47eb7827…51ef，status=0x1（正确）。
- luna-pause-resume ledger 1185 = eth_getBlockByNumber(0x50e7da7)，raw SHA 2c5dd2a6…186c，读 ["status"] 即 KeyError('status')（旧行为，已重放得到同一错误）。
碰撞普查（新日 491 行）：10/08 172 行中 85 行的 receipt/trace seq 在当前命名空间指向别的请求；10/09(138)、10/10(134)、10/11 边缘(47) 为 0 碰撞（10/09 seq 超出当前 ledger；10/10/边缘来源即当前 OUT）。

## 修法
srcstore.SourceStore：只按 (source_root, seq) 取响应，且必须同时满足 ledger 中 method、params[0]==tx、raw 文件 SHA256==ledger resp_sha256，否则抛 SourceError。
resolve_row：对 [luna2, luna-pause-resume, ROOT, MULTI] 逐个验证 receipt+trace 双证，多源同时命中必须 raw SHA 完全一致，否则判歧义失败。
route_src：不改 stage3.route 原逻辑，仅把它的 receipt/trace 输入换成"已验证源"的内容；strict_load 只放行这两个 seq，其余 KeyError 即失败。refs 改为 {source_root, seq, method, params0, raw_sha256}。
worker 对 SourceError 直接中止（不 catch 跳过、不设 status=0、不造默认值）；非来源类路由异常记为 classification=UNKNOWN（保留，不当 0）。

## 碰撞样本真实全链（proof_collision.json，SHA b1da4f3a…0d0e）
选 10/08 碰撞行，全链：stage1c 完整性复核(S3 重建/cls3/usd3 与存档逐位一致) → source-aware route → 分类 → 真实 N-1 仿真 P(eq)=OK 且 P+1=REVERT INSUFFICIENT_PROFIT → estimateGas → 整数 floor=(13*gas*3*baseFee+9)//10+2e13 → 净值。
- 0x02fc9132…（receipt 碰撞+trace 碰撞）：路由→NON_WETH_QUOTE（非 EXEC，路径通，不再 KeyError）。
- 0x0306e37e…：EXECUTABLE；P=1,045,654,113,660,748 wei；gas 424,927；floor 60,972,991,077,200；净 984,681,122,583,548>0（双证 OK）。
- 0x041ec4f5…：EXECUTABLE；P=712,047,953,151,482；gas 723,397；floor 80,679,408,436,400；净 631,368,544,715,082>0（双证 OK）。
- 0x03a9770d…：UNMODELED_HOOK。

## 代码/原件 SHA256
srcstore.py 3e8c5405c09980df843ba378fda720d9a80e34e2dbf3f15e36d98d6b09c183b7
route_src.py 440a06e2268dc3d507c75889f77c273cc1e3c768dc4d7f1c45c83d4f3845090c
pipeline_lib.py 7a22755486f270cd2708350bc68ff61e77039d9c9693208920707b6adc5bd1ba
proof_collision.py cb10d67a4ed41d02de43aadf34a816161c6b63899317e2b71c2915820b6ff454
run_new.py 3e1f9d73f83f8944492f4cb257505843555ed3b0bdea4dbcd64c6d487ce501c6
client.py(仅 cache_sources 增加 luna-pause-resume) db747936106067ce6889c756759f12f57d67351a45cc982e66c38d1c4bfded3e
health_gate.py(原样复用) e26dc06d3b5da956e23ec9b80ce14defb707da93a92f9cece213bdd63b22f212
pkg/stage3.py(原样复制) 5d89dafb1edc54b1f4502cbd6e3392dc2e269b6f64a080602e140b924c099bb6
旧 queue.py(出错原件，只读保留) d6f5ffbc6d630f702e8acddb409eee2c5e26c7e7b81a5d979cc6e917a0339c68

## 后台
worker PID 3825694（run_new.py，nice 19、AS 4GiB）、guard PID 3825968（guardian2.py）；启动见 START_new.txt；截止 2026-10-16T07:34:35Z (epoch 1792136075)。

## 补记（最终态）
- 更正：本文件实际写入时间为 22:55Z（正文“22:57Z”笔误）；接手 22:47Z，修复+碰撞样本证明在约 8 分钟内完成。
- 全量结果见 REPORT-K1-7D-SONNET.md / RESULT.json / manifest.json。run_new(3825694)、run_comp(3871410)、spot_old_reroute_live(4184190) 均已正常退出，无存活后台进程。
- 旧4日657行用同一 source-aware 路线重跑（spot_old_reroute_live.json）：657/657 与冻结分类一致，0 分歧。
