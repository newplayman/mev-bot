[ESCALATE] T127：M4源码包初验后，真实AMD离线构建已启动。

- 27350两条截止/完成通知合并验收。交付200源文件SHA匹配，Cargo.lock=ba1c1886…df631；源码archive SHA056702c040e8dd92303be2558e4c2aa07f140068a3255ce73ad74b3db2429537，245归档成员无链接/越界，禁删scan无命中。
- 未交原cargo实证，原build_run.sh把ulimit/SHA/cache错误||true忽略，未直接执行。ROOT新strict版仅收紧失败阻断与archive绑定，原件保留。
- 12运行文件26,181,918B上传后逐项SHA再核；root manifest24db8f23c9f1cef1d92397c4598bd96d8ab08eb72d7a9dff07418fe472473e4b。
- 实际AMD /data2/liq-m4-build-20261015T040303Z，04:25:23开始，wrapper2475920/startticks42137997，原stderr已出现真实cargo依赖编译。
- --offline --locked --release -j1，4GiB/oom1000；编译720s、全任务900s有限上限。本机内存初核13,586,100KiB可用，census与build合计硬帽8GiB；旧/home只读cache534272KiB复制到/data2，未新写/home。
- 新binary尚未生成，主case回放待编译成功后最多有限2次；构建或退出0均不等G1通过，有效仍1/20。
- 作者称四块无parent是旧说法，不采；真实parent T122已采齐。四块样本接线/真实oracle/增量span尚未验收，不把源码说明计作新有效数。
- 前台SSH会话3800运行，退出会通知；0本轮新增链RPC/官方feed/真实key/签发/部署，不在节点机执行。
- 证据：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-m4-companion-build-20261015T042457Z/{root-intake.json,verify.stdout,actual.stdout,actual.stderr,launch.json}；远端out/start.json与build.stderr。
