unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

一级15:06裁A，codex gpt-6-luna high钱码例外，只写码+离线测试。唯一authorWT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/wt-probe-lite-money-b206f73f；所有exec workdir显式此绝对路径，所有edit绝对路径，禁止root错误同名旧文件。基准 d7138e0411a6edf445c18827f11c4df7959ea418/source e8f0d75f34f272576a5e17ac5b7c218b80b01787a84342fb42de9a7c6ca8063c。
rpc() urllib.request.Request 第35行 headers添加 'User-Agent':'Mozilla/5.0'，只有1行替换（diff1add1del）。不要改钱码其它任何行。pins/baseline/费用/nonce/目标/预算300/142/82/expiry及所有STOP/last_ts年龄闸不动，总代码143行不变。
一级已经独立实测两个免费端点Default Python-UA403、Mozilla UA200/chainId8453，raw仍由一级保留，不冒本worker有真因果。root两次真readonly各1chainId403，原R5 used89/300余211，不reset不创建gas账。
复用lite-lastts-r2-hcv8i545的最终11测试到新唯一OUT(tempfile.mkdtemp外置留存)，新增真实生产rpc() 构造Request的headers counter：spy收到 Request.get_header('User-agent')==Mozilla/5.0，Content-Type原值，实际调用链guard→reserve→mockurlopen；default-UA对照模拟403/explicitUA模拟200，判据翻转；至少头断言+原11全回归同SHA全部过。禁止真实RPC/SSH/key/签名/广播、不能patch整个rpc或final为PASS。不删旧输出，脚本/日志open x，新测试附加在新唯一OUT。
提交精确唯一source修改后冻结，交完整commit/sourceSHA/pinsSHA/diff/rawstdout/exit/实际mock计数/HEADclean，预计15:10Z交；源冻结先回SHA让独立复核开跑，测试收尾再回。只提交author源码和自有报告。
