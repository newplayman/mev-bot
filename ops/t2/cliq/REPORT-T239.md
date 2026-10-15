[ESCALATE] T239 裸agy-task也复现0B；守护不是复现的必要条件
- 遵一级18:16，原三题之一T045同规格，仅替换唯一worktree/OUT；裸agy-task，明确unset AGY_CPA_TARGET_MODEL，TMPDIR先建实目录；未挂退出守护/hard-window/pgrep/额外包装等待。
- 18:18:02Z agy-task launch exit0，stdout：“agy-task started pid=28594 wt=…wt-liq-agy-bare-t045-t239-20261015T181751Z log=…/worker.log”。这里只是启动器返回，不能冒充worker exit0。
- 复核wrapper28594已不在；launch.stdout232B、launch.stderr0B、worker.log0B、OUT0文件、model-trace不存在；TMPDIR为实际目录mode0755。worker自身退出码未捕获，不凭消失判成功。
- 按要求原件已贴齐：ops/c2/liq/agy-bare-diagnostic-T239-20261015T182100Z/（ls-la.txt、stdout/stderr/worker与result）；外置绝对路径见result。
- 裸跑仍空，不能把自定义守护认定为元凶。原三守护静态：exit/deadline只通知，hard-window设在18min+120s，首轮约1min内退出，时间不支持它提前触发；未改共享agy-cpa或其thinkingBudget。
- 已报一级，未盲目另起第三次；下一次新任务仍agy优先，请一级结合父进程生命周期/spec/TMPDIR继续定位。high只记请求slug，真实推理档位未被harness区分。
