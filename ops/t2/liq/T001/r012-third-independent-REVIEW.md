[DONE] R012 独立复审（只限本地 fake transport；不构成 live READY）
基线：HEAD 3745763aa55b6d54928b53108c7fed0d2f181522；runner SHA256 24427ec1a4892ef4d9b8a33fea50a7abb00206f898d1d40a570e8a08ed77a15a。
测试：四旧模块 + test_r012_recovery_invariants.py + test_r012_bm_requirements.py，52旧+4新=56 passed；stdout SHA256 ad2045c60228593b3776000943fcefa8ab93bf6ca98f2ec4866808135a3c9dd3（外置 TMPDIR）。
B1 PASS — r011_send_prepare.py:643-657,864-874；estimate G+margin/hardcap、L/L+1、扣除 gasUsedForL1 校验及实际L记费；test_r012_bm_requirements.py:test_b1_estimated_gas_margin_is_bounded_and_receipt_accounts_l1。
B2 FAIL — r011_send_prepare.py:786-797；发送异常若非特定 socket 文本即 UNKNOWN 立即停，不对可能已广播的对端查 canonical；扩展 test_post_send_route_exception_still_canonical_settles... 将异常改为“ambiguous send failure”即可复现未结算/无实际费。
B3 PASS — r011_send_prepare.py:535-548,721-727,786-798；canonical host:port冲突拒绝，>5ms作废；socket已广播异常路径会先 canonical结算且不计样本。样本按 run+nonce+route 去重跨run累计，hardening.py测试:test_b4_route_samples_count_every_participating_route_across_runs。
B4 PASS — r011_send_prepare.py:39-98,652-657,697-714；INTENT/SIGNED/PENDING重开阻断、实际settled费用和未结reservation、每route参与样本跨run累计，flush失败旧反例确认发送前阻断。
B5 PASS — r011_send_prepare.py:390-416,1018-1038；只读preflight先于key访问；路由send能力UNKNOWN，不调用getCode/nonce/send探测。仅离线mock验证。
M1 FAIL — r011_send_prepare.py:176-196,274-284；同连接sock换代与线程元数据反例通过；但rate limiter.wait发生在deadline检查外且DNS解析无绝对deadline保证，故未满足deadline覆盖limiter/DNS/read全路径。
M2 PASS — r011_send_prepare.py:461-468,668-674；仅运行时key path文本正则校验、异常脱敏；本审查未打开key文件。
M3 PASS — r011_send_prepare.py:418-439,803-874；receipt缺字段/非法hex归UNKNOWN并journal保留；测试:test_m3_missing_required_receipt_fields_are_gate_errors 与旧缺blockHash反例通过。
父级指定R011C审查文件已读；R012-SEND-SPEC在本tree和指定父工作树路径均未找到，故按用户本轮逐项要求核对。未访问HTTP/RPC/feed/WSS/SSH或任何key/live入口。
结论：因B2、M1 FAIL，不建议父级合入或推进；现场数据未验证，不作READY判断。
