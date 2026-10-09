[DONE] R012 第五次独立复审：限定离线 fake；结论仅为代码审查，不代表 live READY。
基线 6b72aaae5eb1b7ec23ec56c883c3bec5867eab75；作者 HEAD 同基线；runner SHA256 242c7106eea38d8c57d83be9a6f76a4ebdfea2613b307ee6df2f3dc7402db0fa。
限定六模块：61 passed；stdout /Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-fifth-audit/suite.stdout SHA256 2a364a3fd99cbd0193b91fb41507307e9ddc538c23d556a71a18edc7b8856354。
对照第四审查代码：59旧用例全部保留；本提交只新增 test_r012_dns_bounded.py 两例，无旧测试删除/弱化。
B1 PASS — r011_send_prepare.py:637-657,941-960；旧反例 test_b1_estimated_gas_margin_is_bounded_and_receipt_accounts_l1；六模块复跑。
B2 PASS — r011_send_prepare.py:469-474,827-842,889-947；LOSS_ACK仅窄去重，其余UNKNOWN；在途reservation不释放，等canonical，未见重试。
B3 PASS — r011_send_prepare.py:535-548,801-816；同host:port拒绝，limiter超5ms先判INVALID；旧反例见第四审报告。
B4 PASS — r011_send_prepare.py:39-98,697-714；旧反例覆盖跨run reservation及route参与累计；六模块复跑。
B5 PASS — r011_send_prepare.py:477-510；只读元数据路径先于key读取；离线覆盖，不做现场探测。
M1 PASS — r011_send_prepare.py:214-241；两全局DNS槽跨域名/transport，超时槽保留到解析线程退出，迟到结果不会connect；test_r012_dns_bounded.py:11-110。
M1 额外反例 PASS — fake Thread.start 抛错后两槽均可重新获取；原始命令输出：worker.start exception releases exactly one slot: PASS。
M1 收尾限制 — 两槽永久挂起可使canonical轮询超时并停止；INTENT/SIGNED仍保留reservation、没有下一nonce，属UNKNOWN安全停机。
M1 测试瑕疵 — 六模块stdout另有一个 late-DNS daemon 的 BoundedSemaphore over-release warning（suite.stdout:4-18）；隔离DNS模块2 passed无警告，系测试monkeypatch与迟到finally竞态，建议后续修测试同步。
M2 PASS — r011_send_prepare.py:461-468,668-674；test_m2_key_text_validation_is_strict_and_redacted；未打开任何key文件。
M3 PASS — r011_send_prepare.py:887-915；test_m3_missing_required_receipt_fields_are_gate_errors；schema异常受控UNKNOWN并留journal。
安全边界：未访问HTTP/socket/SSH/RPC/feed/WSS、key、钱包、~/rh或live/preflight；签名只限既有fake。
审查报告已单独提交；审查分支提交后clean。仅离线代码证据，不构成实盘放行。
