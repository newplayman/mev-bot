[DONE] C053 借调RH HOOK-M1实际派出；测量在途非结果通过
实际启动：2026-10-15T19:19Z；阶梯v3第一档/第1次，model=gemini-3.8-flash、原生effort=high，agy2入口。
- worker91461 / launcher91456 / 守护91702（20min约19:39Z），实际ps存活。
- OUT=d3-111-claude:/data2/c2-nevm-hook-m1-20261015T191900Z；所有编译/脚本/raw/测量结果只在AMD该唯一新目录。
- spec=ops/c2/nevm/HOOK_M1_20261015T191900Z/SPEC.md；SHA256=58e962dd1b4d73ff04eeada31411e8fde9b4146ad041414b503e471d3f87f32d。
- spec首段明确直接执行到交付、不出计划/不请求确认；长批跑交AMD后台并留realPID/≤6h守护，不把在跑称完成。
- 128是样本笔数，原毛利约$619.5/天为加权竞品容量；要求128逐PoolKey/hook权限/codeSHA，multi-hook按tx并集避免重复计钱。
- 源stage3使用DeaDbeef仿真地址；新单明确用我方真实地址0xfa63…在N-1 codeOverride、必要初始化逐slot披露，不造池/借贷余额。
- 不把无ReturnDelta等同安全；逐笔P/P+1同状态成对实证、真实gas/baseFee/floor，样本/权重/竞品付款前与实留分开。
- 仅自家AMD127.0.0.1:8547；health syncing=false且执行层≤30s，否则停新RPC；无次数帽，建议≤5rps。
- 0key/签名/部署/发送/外部API；仅只读测量变体编译，不改原合约/生产；nice10/≤4GiB/-j2，不跑代码agent到Ohio节点。
- 输出REPORT-HOOK-M1/RESULT.json/rows.jsonl/hook_summary/manifest；交付后父级抽核，暂不评价可回收金额。
