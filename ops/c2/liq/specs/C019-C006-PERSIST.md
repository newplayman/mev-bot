# C019 C006 守候常驻化（一级 05:0xZ 指令；硬期限：05:43Z 本轮截止前接上，不得断档）

GOAL：Ohio watcher（当前 PID 91666，04:58:10Z 起，max_runtime 2700 s → 约 05:43Z 退出且不自动重启）与 Mac 镜像器 / 通知桥（PID 87389 / 87391）改为持续值守：由一个监督循环在每轮结束后自动开下一轮（或改为常驻），直到 2026-10-16T23:59:59Z 硬截止。

必须保留的闸门（全部跨轮生效，以持久状态 / journal 计，不得因重启清零）
1. 日运行上限 20 次（UTC 日）。
2. 日 gas ≤ $1（以及 10/16 前累计 ≤ $3 的探针授权）。
3. PROBE_STOP（或 LIVE_STOP）存在 → 当前轮立即停，监督循环也不续期。
4. 退出原因为 UNKNOWN / 异常码 / 闸门触发（预算、journal 不一致、SHA 不符、预飞失败）→ 监督循环停机、不续期，并 t2-notify c2-liq。只有"正常到时退出"才续期。
5. 单实例：flock / PID 文件，监督循环自身也单实例；续期间隔 ≥5 s，每小时续期 ≤4 次（防抖动循环）。
6. 不连官方 feed；runner `r028_trigger_runner.py` SHA 仍为 99f9b550…，不改发送 / 签名 / nonce 代码。

先保不断档：05:43Z 前若常驻化来不及测完，先用最小监督循环（等 PID 91666 退出 → 检查退出码 + STOP → 用同一 watcher.reviewed.json 再起一轮）接上，再补测试。

交付：代码 + 测试（新增：正常到时续期 / STOP 不续期 / UNKNOWN 不续期 / 日上限跨轮累计 / 续期限速）；Ohio 与 Mac 上的新 PID、锁文件、首次续期证据（05:43Z 后第二轮 PID）；提交到 liq/c006-timed-autofire（`git add <具体路径>`，message `liq: C019 c006 persist`）；`[DONE]` t2-notify c2-liq。禁止删除；密钥只按路径引用。
