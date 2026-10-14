unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
0RPC/HTTP/SSH/key/sign/send/生产操作。只新外置路径产物，不提交、不改旧交付，不执行旧脚本到AST+rg防删检查通过；不后台/spawn，不预写结论，变量推导可翻转；未知不填0。前台轻量，09:55Z硬限，原raw保留。报告<=35行+精确SHA/file:line/实际命令/计数。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-method-composition-readonly-474cb491
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-method-composition-readonly-474cb491
一级09:01只读逐块请求构成。仅本地acceptedsource /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/drpc-freekey-residual-1c5fe32b685146ef91db350f5acdab1b/parent-review-52ced942ee38473daf2f5855db629f0c/snapshot和现有data/run_7d runtime/out/json/raw/observer-combo-root/observer-combo-retry-root中的本地复制日志。0新SSH/网络/key。逐块 getLogs/receipts/eth_call/head真实次数与端点/429/408；原日志无method计数则actual UNKNOWN、static conditional count另列，endpoint totals不能当method；keyed transport仅eth_call可据call入口推断但明示无perblocktimestamp关联。重点澄清每块是否都eth_call，vs仅事件块批量; head刷新间隔/lagProvider aging30s使capsnormal等。不能预判付费一定能解决；给唯一最小方法计数仪表补丁方案供一级后审，不修改生产accepted三源。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


