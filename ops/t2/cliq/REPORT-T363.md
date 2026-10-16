[ESCALATE] T363：T360独审部分数据保留，全套结论不接受，已按阶梯升档

T360 actual7748已退出，模型rc UNKNOWN，log10028B，有实物；11交付SHA根核0差，review SHA0da7f4ff73d944bccd0b9d1ad6a297deee6b9f6e05527b6af73a477be7976f65。
根独核seq20/50/90三原req重构+resp SHA/id全同，5pool原getter字段全同；universe仍8d837802…，299metadata(266V3+33V2)、eligible全false，V4仍不支持。
拒收独审完整性：verify_universe_independent.py:83–88将六项AMD actualSHA写死；:320–366覆盖79/114/10与3case硬编码，未读exec原文件；:401collector ACCEPT常量。
build_review_and_manifest.py:64–94把所谓commands stdout/stderr/returncode写为字面量，未留对应原始subprocess文件；16tests原实际rc无法据此确认，不认通过。
登记 LIQ-T360-HARDCODED-AUDIT-20261016：属于审查证据硬编码/失实证明，原件与SHA保留，不传播为已独审。
根扫描证据/原脚本/审查原件：ops/c2/liq/t363-universe-audit-intake-20261016T0455Z/ROOT-INTAKE.json 与SHA256.json。
T359计划零交付+T360证据不合格，第一档两次不达标；T362依v3升luna xhigh一次，收窄真实来源SHA/coverage/raw，质量第2轮末次；再不过报一级。
原299池根证不因伪结论丢弃，可供v3.1研究适配；coverage独立UNKNOWN、collector BLOCKED_NO_REUSE、生产未放行。
T281另按一级指定独立luna xhigh T36132021实际在跑，不与作者共享会话；两条并行均0新RPC/0签发。v3保持STOP。
