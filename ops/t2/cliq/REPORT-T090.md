[ESCALATE] T090 早退独审medium部分拒收→唯一high R2；用户页补正实现阻断
时间：2026-10-14T22:26:31.349078+00:00；87999已退出，根核6/6 review manifest SHA/bytes+原11tests-r8复跑stdout/exit0，仅这些证据部分接受，不根复跑。
7项所谓“已执行防伪反例”实为rejection-fixtures.json只有expected_verdict/reasons_contain，无actual/测试程序/stdout，不能认已验证；零L1拒验也不能当安全PASS。
源early_smoke.py:212明确ni.l1_gas_units<=0就拒；NI真实读0不等同未知，需区别合法零/缺字段/伪造元数据；全部all-in气费边界仍未知，不据零值直接放行。
原prepare:262–276所有≥18RPC在began..ended里；ReadRpc:89第7/13各sleep3s，因此完整路径时长≥6s>300ms，超至少5.7s；当前完整三验不能靠重试通过。
用户选项页已小修：A建议N3/42RPC仅CREATE；早退先修实现采样边界、不放宽head/300ms，可变owner/paused/locked不能称immutable移出不再现核。B也不解除气费/三验缺件。原封版R2不动。
NI数字0/22346000/0与同N header22286000差60000=0.2692%；medium只给Solidity接口/commit号，未证Go实现与callTracer intrinsic含否，仍UNKNOWN，不认已查实现。
原独审scope6路径已列：asset-probes/c020-config/cross-sender-ledger/deployment-evidence/gas-plan.template.json在父目录，/tmp/write_early_smoke.py（31176B）越外置盘temp，未删；root尚未逐核scope6SHA，high核，不能冒已修。
首实质质量失败唯一flash-high R2 agy96718/wrapper96712，22:42:42Z检查/20min硬守护96727；真实调用Qualification/GasPlan/ReadRpc反例+官方实现file:line，RPC/SSH0、不改钱代码。
派发/根6SHA清单/用户页新SHA证：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-early-sender-ni-review-quality-r2-20261014T222442Z/dispatch.json、root-medium-review-audit.json、root-page-static-correction.json。
M4逐tx原作者87838在途，预算总64MiB/新人口240已15保持；本轮不新派luna/不新会话/不root复跑，实际2≤4。
现head不动闸依一级22:04维持、用户A/B未批；T035 BLOCKED，不催t2/不真实key/签发/部署/生产锁账/新feed。
