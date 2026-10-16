[ESCALATE] T598 完整最终sender非作者全链审已编排；等待作者冻结，不冒在跑模型

{
  "status": "WAITING_FINAL_AUTHOR_FREEZE",
  "author_actual_pid": 81604,
  "author_tier": "gpt-6.1-sol/high",
  "guard_pid": 95935,
  "guard_is_not_model": true,
  "audit_actual_pid": null,
  "audit_model": "gpt-6-luna",
  "audit_effort": "xhigh",
  "spec_sha256": "23bb4440a6267eb43bbec5136ac467aa52004775f0eae8d34edb0fd6f3520c0f",
  "controller": "/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t598-t579-t595-fullchain-nonauthor-20261016T201627Z",
  "rules": "only starts new independent session after author exit+unambiguous final manifest+every candidate SHA+frozen pins; no moving-target review",
  "latest_observed_tests": "candidate-v3 139 passed; newer candidate-v4 full subprocess CLI exceeded300ms (140pass/1fail); author adding pre-started sender scenario without changing original300ms gate. No final verdict yet.",
  "production_actions": 0
}

独审范围为T579整个正式CLI/批量入口/本轮R7资金与时钟/nonce与cross-sender/真实record接口/最终shape gas与L1/候选税scope/签发与receipt/账本收尾，并含T595增量；不是119/139tests摘要。缺scope机器绑定即REJECT/待修；真实生产证据未齐单列NOT_READY。模型实际起后dispatch另记PID/新UUID，不把95935守护算模型。当前0生产操作。

续检查点：candidate-v5全141测试rc0；先就绪CLI正例producer_to_final_gate_ns=70678000（Mac合成回环，非Linux/真实RPC预飞）。candidate-v4冷启动超300ms失败原件仍保留，不重置producer mono、不放宽闸。作者尚未交最终manifest；guard95935非模型仍等待，未声称独审已实际起。
