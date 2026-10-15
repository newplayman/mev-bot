[ESCALATE] T111：真实AMD release构建验收通过；立即接主fixture有限回放，G1仍待实测。
UTC=2026-10-15T01:36:44.607255+00:00；实际build launcher.exit=0/out/build.exit=0，01:30:57Z结束；root已拉回原build stdout/stderr/result/start/source-check，监护13736自然结束，不凭通知退出判通过。
原stderr Finished release profile in8m29s，5个unused变量warning，不运行cargo fix/不另改源码；编译用时不是G1交易热路径延迟。
远端真实binary SHA256=b5e5b6ad361b74c16844be419ea11fab14c0e0afccf0fc4bfb44ab273b686ac0，与out/result.json全同；compiled source已再次sha256sum -c199项全部OK/exit0。
源码归档5aa7fcee…85c9、Rust blockpack b6d4b1e7/CLI d0a3b048不漂移；二进制对应新locked/offline/j1 release，不用旧R3binary冒充。
构建原件=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-m4-amd-release-lockfix-20261015T012156Z/amd-build-output，编后源核post-source-check.stdout/exit0，原AMD stage保留不删除。
旧driver另有必现KeyError：validate_build_provenance验证结束后，向binary-only expected索取runner/cli/blockpack三key，而三key实际在source_expected。未修改Rust或放宽任何闸。
根按“小修”在唯一新副本机械改1行return为source_expected与expected元数据并集，加原因注释，原driver e96d8186保留；新driver e9e92e995b6889e732c3905635f10418c9abf6779895fd2260b2d42657b02c90，语法compile0。
新文件m4_amd20_driver_provenance_fix_20261015T013439Z.py；改动差异/root-driver-diff.json，未据此自认测试通过，交三级实际原KeyError复现/新4SHA返回/坏SHA拒绝。
已派新集成任务agy medium21450/wrapper21444/guards21486,21487/hard21488至01:52:39Z，首次新release+真实fixture验收，非旧独审第三轮；不新Codex会话、不改原M4引擎。
任务最多2次同主块前台有限回放（最多60s/次、4GiB/nice10/oom1000/研究锁/新/home路径），优先新driver真实run，必要时一次直接CLI诊断；保留原stdout/exit/result/hash，不起daemon/编译/RPC。
真实数据输入wt-liq-m4-real-parent-wire-20261015T004717Z/evidence-20261015T004717Z，45SHA已核，packet0ff6683c…04c3，parent两池6值=真实raw，typed286B/registry/fee同值；原交易/trace/槽不改。
新数据pool proof header响应与sources全局旧header不同、CLI先截prefix后load的实际缺件风险已明确交执行器；运行如报UNKNOWN要列实际字段，不抹缺件/不偷用idx2作为输入/不补常量过闸。
验收项：真实N/hash/trigger1与arb2、receipt状态/cachemiss/三槽oracle、gross独立算与2811265606741776比较差、ABI/RLP bytes/隔离签名恢复/单span与阶段，重复两次仍只1不同N。
此任务可使用冻结代码内部隔离test-key（chain0/inert0x111/value0）离线benchmark，不读真实key、不广播；编译成功不提升生产sender资格或LIVE。
新dispatch/根证=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/m4-real-release-primary-replay-20261015T013439Z；spec M4-REAL-RELEASE-PRIMARY-REPLAY-R1-20261015T013439Z.md。
known安全快照root-safe-models.txt：实际1agy<=4，旧build与监护已退出，不为凑数派额外；新home研究stage受目标<85%闸，/data85禁写、i4i包不执行。
家庭预算仍observed237/21778865B下界、charge269/67647615B，余211calls/200787841B；本轮RPC0/联网下载0/新feed0/真实key签发部署/生产锁账/LIVE0。
当前真实different块1、G1有效仍0/20（回放尚待本单），p50/p90空；未出第一有效数不扩200/盲采20。下一步按实际结果接受或修具体缺件，T035/head A-B仍BLOCKED。
