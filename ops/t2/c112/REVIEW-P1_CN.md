# REVIEW-P1（c2-gen，2026-10-12）：退回小修 → P1b

安全部分通过：value=0、to=from、费用上限按账本检查、停止开关、key 文件 600、keygen 拒绝覆盖。以下各项必须改，否则测出的 R 无效。

1. **【必改】信号到发送之间有 4 次同步 RPC**（chainId / nonce / baseFee / balance），每次约 0.3–0.8 s，会把 R 人为抬高 1–2 块。
   - 改为：在等信号之前就预取并缓存 nonce、baseFee、余额、chainId，再做预算检查。收到信号后只做"签名 → 发送"两步。
   - baseFee 用最近一次 newHeads 或 flashblock 的值，maxFee 按 2×baseFee+priority 计。
   - 每笔上链后刷新缓存。
2. **【必改】旧信号**：等 10 s 间隔时，队列里会积压旧信号，之后取到的是几秒前的信号。
   - 改为：间隔到期后清空队列，只用"在开始等待之后才收到"的新信号。
   - 记录 `signal_age_ms`（从收到信号到签名开始），要求 <20 ms，否则丢弃并等下一个。
3. **【必改】FB 通道目标 index**：规格要求信号 flashblock 序号 i 覆盖 0–10、每档约 2 笔。
   - 改为：按轮转表（0, 1, …, 10, 0, 1, …）只在收到目标 index 时才发送。
4. **【必改】上链 flashblock 序号永远为空**：`raw_hashes` 只遍历 dict 的值，而 flashblock 的 `metadata.receipts` 是以 tx hash 为键的 dict，键没有被收集。
   - 改为：同时收集 dict 的键。
   - 用样本 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/d/` 下 U26D 抓到的 fb_*.bin 补一个单元测试（Mac 没有 libbrotlidec，样本可以先在测试里用 JSON 版构造；brotli 分支在目标机上验证）。
5. **【改】预飞只检查本次通道需要的 WS**：publicnode 的 newHeads WS 在 U26D 上曾持续 keepalive 超时，不应因此挡住 FB 通道。
6. **【改】增加时间字段**：`signal_to_send_ms`（收到信号 → 发送请求发出），以及 `send_return_ms`。summary 给出 R 按信号 index 的分布。
7. **【补】HTTP 层**：`urllib.error.HTTPError` 的 429 或其他 4xx 要在 events 中写明状态码再停止（现在虽然也会停，但没有记录原因）。

改完写 `REPORT-P1b.md`，然后接着做 B1。
