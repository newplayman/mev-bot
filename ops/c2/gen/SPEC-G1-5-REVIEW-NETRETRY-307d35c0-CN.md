unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


0RPC/HTTP/SSH/key/sign/send/生产操作。只新外置路径产物，不提交，不改旧交付。脚本先AST+rg防删检查。独立读取raw计算；缺状态UNKNOWN，不拿后见赢家当输入。所有回放sign边界mock无密钥无链。前台执行，禁止自己后台/spawn。10/14 09:50Z交报告<=35行+source file:line+SHA+计数raw，未达如实部分交付。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g1-5-review-netretry-307d35c0
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-5-review-netretry-307d35c0
网络失败第一次重试，不算质量轮。原审 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-5-review-accce4a1 Remoteclosed/grpc2无产物。完整依据原spec /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/gen/SPEC-G1-5-REVIEW-accce4a1-CN.md，原DATA /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-5-transmit-gap-20261014T074355Z-b315d9d9。独立审源码/raw/SHA/flashblock真transmit应用stream、告警实际触发，不把ACK或将来意图当真实流。报告事实/资格缺口/最窄fix，不能预判PASS。
