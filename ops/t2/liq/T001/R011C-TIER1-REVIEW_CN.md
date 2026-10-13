# R011C 一级审查（2026-10-09 16:20Z）— 结论：NOT READY，不交用户

对象：`wt-liq-r011-send-prepare` HEAD 540e2c6b，runner SHA256 995886f8…ffa76（一级本地复算一致）；
一级复跑 `pytest -q tests/test_r011_send_{prepare,hardening,independent_review}.py` → `25 passed in 0.25s`。
安全骨架认可：发送不重试、ACK≠winner、签名前 nonce/code/chainId 门、预签前预算预留、无 key 打印。
问题在于**功能上第 1 轮就会停机**，且 RH 官方路由的比较有系统性偏差。

## 阻断（全部修完 + 独立复审后才可进入用户预飞）
- **B1 gas 语义（runner.py:301-302, 392, 460-462）**：Nitro/Orbit 的 gasUsed 含 gasUsedForL1；T8 实测 RH 上为 0–28,497 单位
  （`docs/onchain-research/20261009/T8_RH_WSNET_LIQ_DEEPDIVE_CN.md:81`）。L1 分量>0 时，gas=21000 会被 sequencer 拒绝
  （intrinsic gas too low），或回执 gasUsed≠21000 → 花钱后停机。改为：预飞对 canonical 做 eth_estimateGas 得到 G，
  gasLimit=G+余量（上限写进配置），两笔分别为 L、L+1；回执校验改为 `gasUsed-gasUsedForL1==21000` 且 `gasUsed≤gasLimit`；预算预留用实际 L。
- **B2 败方报错=停机（runner.py:402-422）**：同 nonce 对决中，败方入口按预期会返回错误（Nitro sequencer 对 nonce too low 同步回错；第三方入口的
  败方行为未知，须由预飞或文档确认）。现在任何 send 错误都会让整场停机 → 第 1 轮即停。改为：仅把**窄白名单**错误
  （nonce too low / already known / 去重类，匹配规则写死并测试）记为 `LOSS_ACK` 后继续等回执，胜负仍只看 canonical 回执；其他错误照旧停机。
- **B3 限速器偏置（runner.py:92-95, 381-386, 404-406）**：每轮发送前对 canonical 连续 3 次读取；如果 canonical 与 rh_official 同 host，
  rh_official 过 barrier 后还要在限速器里等最多约 1 s，对手却立即发出 → 系统性压低 RH 胜率。改为：config 校验禁止 canonical host 与任一路由 host 相同，
  **或**在 barrier 前等待，直到两路 host 都有空闲 slot。发送时的 limiter 实际等待时间写入 journal，>5 ms 则该轮作废（标 INVALID，不计入胜负）。
- **B4 无持久 journal（runner.py:374-470, 581-584）**：只在全部成功后才 print；任何中途停机都会丢失之前的胜负、花费，以及在途 nonce/hash
  （V2 审查的 probe 已证实 caller_observations=unavailable）。改为 append-only JSONL，每条 fsync：签名前写意图；签名后写 hash（不写 raw）；
  发送起止写 UTC + monotonic ns、ACK 分类和延迟；回执写 block/index/gasUsed/gasUsedForL1/effGasPrice。启动时读 journal 作为跨次运行的花费账本：累计花费 + 预留 > $1 则拒绝启动。
- **B5 缺只读预飞模式**：目前的“零发送彩排”全是 mock。新增 `--preflight-only`：对真实端点做 chainId、EOA code、nonce、baseFee、estimateGas，
  并探测各路由支持哪些方法（BlockRazor/EIRA 的发送入口可能不支持 eth_getCode/eth_getTransactionCount，现行预飞会直接停机：
  读类检查以 canonical 为准，路由只要求 chainId 或 send 方法可达，不可达则记 UNKNOWN 而非伪 PASS），**在打开 key 文件之前退出**，输出脱敏 JSON。

## 主要（影响结论效度）
- **M1 冷连接（runner.py:158-159）**：每次发送都新建 opener，要经过 DNS+TCP+TLS，测的是冷启动约 3 RTT，不是路由本身。改为每路预建持久 HTTPS 连接，
  barrier 前 ≥1 s 先预热，在已预热的连接上发送，journal 记录连接是否复用。
- **M2 key 读取（runner.py:368）**：`read_bytes().strip()` 遇到 hex 文本 key 文件会失败（from_key 收到 64/66 字节 ASCII）；二进制 key 可能被 strip 损坏。
  改为 read_text().strip()，再用正则 `^(0x)?[0-9a-fA-F]{64}$` 校验，不回显。
- **M3 回执字段缺失（runner.py:434-444）**：KeyError（V2 probe：'blockHash'）会以未受控异常逃出；所有字段访问都要包成 GateError UNKNOWN。

## 次要
endpoint 去重改用 host:port（runner.py:270）；request_id 跨线程非原子（无害）；Arbitrum 忽略小费，要求 tip>0 无害。

## 后续顺序
1. luna medium 修 B1–B5、M1–M3，并补对应反例测试（不删旧测试）；
2. 新的独立 luna 复审；
3. 用户在 Ohio 跑 `--preflight-only`，一级审输出；
4. 一级给出 live 命令，由用户执行。
任何一步未达标即停止。C2 收尾优先于本项。
