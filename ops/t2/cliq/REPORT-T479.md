[ESCALATE] T479 T475原REJECT已验并保留；T477最终410同非作者84131已实际接续

UTC 2026-10-16T12:27:11.680400+00:00。原件 `ops/c2/liq/t479-t475-intake-20261016T122711Z`。

- T475 actual62261自然exit0/638864B，原review2d872af7691aab4059f5a7a1736af5279c68e3b8b9ef709e3a4936957fc6de7c=REJECT。原PIDUNKNOWN/author占位未改；审者补充原件给真作者UUID01a13b70…及reserve/cost差额，C2实际dispatch62261另附，不借测试PID。
- 根核原14项+字节保留1项实际exit0且stderr测试名/OK相符；早期harness失败实际exit1与index相符，原始失败日志保留，不计通过。源码当前410清单逐SHA0差，原411→410 pin漂移原因由T1J明确改版，原REJECT不伪改；新补审已钉c56/410。
- 费用逻辑PRELIMINARY_PASS：实签156000×60096000=9374976000000，原ledger reserve9454536000000、差79560000000，不能把trace别名reserve误写成释放额；终态实费0。0.6%/1%/过帽反例与42真实录制原件齐，非生产资格。
- 剩余入口finding：append_t472…:15–18读取evidence后才进lock；native仅≤120s新鲜度，未强制snapshot晚于lock_acquired，也不在锁内重新读nonce/余额。原独审据此新入口REJECT。先前一级09:59第1点曾明确“代码只验事实不验新鲜度，由runbook强制”；请T1J合并本事实裁定是否允许冻结持锁调用序列补足，或仍需作者在现授权最窄修。本线不自改或擅自豁免，不追加。
- 新补审T477 actual84131，12:24:23.551234Z启动，同UUID01a14428/xhigh，旧62261退出后才resume，无并发；spec e445dd60、新OUT证源在dispatch。单列新入口/终态证据与18键。gas review模板仍null、18键是NOT_FINAL草算，不冒称角色齐全。
- bootstrap10/17 00Z到期；当前0key/生产锁/生产写账/签发。
