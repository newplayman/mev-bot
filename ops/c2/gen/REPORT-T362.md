[DONE] T362 T361部分验收与根前台续跑；真实采集仍待编译

UTC 2026-10-16T14:07:09.855557+00:00。T361 PID63602实901.296s截止/日志730B，缺REPORT/READY/COMMANDS及编译退出原件；实际修订collector45574B/sweep25076B/两个r2 bin存在，保留源与二进制，不判零交付。
根实跑13用例全部符合预期：两help、51rps、101blocks、2000001逻辑限额、异URL、缺账、坏JSON、空行、布尔序号、重复序号、sweep离线mock、旧输出拒且SHA不变。原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/rh-t361-bounded-state-quality2-ptusefc4/ROOT-R2-ADMISSION.stdout，远端逐项完整argv/stdout/stderr在 /data2/cgen-t359-bounded-state-20261016T132123Z/out/root-admission-kosf8s1f/commands.jsonl。mock不算真实结果。
100/100预选块原行SHA与首8前缀已核；四冻结文件engine19f79921/quoter a118d335/search55c3b01c/universe c04ea7fd全一致。
根仅机械1行小修：collector refresh失败匹配 starts_with(FATAL:)→contains(FATAL:)，因为原函数包装为source_error:FATAL:；写src-root-final新目录保旧版，算法不改。新collector源SHA b1f478edf3279099879159164819540ae9311efcd2d1c69f0bd6b2521499c1a8。cargo首试PATH无cargo exit127原证保留，已显式工具路径前台离线重编译，session44878，900s/8GiB/nice10/-j2。
通过同SHA核后按T1J13:17原批准直接起首8块N末态，唯一家庭8547，固定样本≤100/逻辑同账≤2M/物理批≤50rps；当前仍0真实RPC、无生产/Ohio/feed/付费/key。缺gas/net/head→candidate明确UNKNOWN，不能以gross冒净。
