[ESCALATE] LC唯一R2部分关闭；17测试通过但政策反例仍失败，不生产部署，不第三轮同guard。
UTC 2026-10-14T05:42Z；actual30198超过一级≤20min会话上限，c2只TERM自有agy模型，snapshot106908B保留；没有停生产/删文件。
未完整交付报告，partial源码四文件由c2单独冻结commit，以该WT git log为准；原d9c/3e3旧源不改。
C2原pytest17PASS/exit0，新增stable缺reason实际拒backoff；旧3新增问题有部分修复。
仍发现Lease.__exit__把任意非Timeout异常(例如ValueError/schema)归network_close，使非网络异常获得30s资格。
host attempt计数用set(timestamp)，六同timestamp真实attempt被合为一，C2第7acquire通过，违反每次成功/失败均计入。
mode/path迁移、生产caller是否显式failure_class/共享ledger/4xx处理绑定尚未核，不认整个host已守闸。
证据followups-0515Z/lc-r2-root-cutoff-audit/{tests.stdout,policy-counterexamples.json}，RPC0/没有feed连接。
两轮冻结部分接受已修边界，未达到一级04:29部署前置；后续只做生产caller只读绑定/新具名scope待裁，不偷第三轮修同module。
