unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
一级11:10执行器纠偏，明确派你 agy gemini-3.8-flash-high；新OUT唯一产物，仅该OUT写入。只读源/交付，不改源/测试/branch/生产，不SSH/RPC/HTTP/key/sign/send，不spawn后台、不管理生产PID、不git提交。每case<=60秒/内存300MiB，前台脚本实际stdout/exit，先AST/rg防删。任何钱包keyfixture内容不得打印。最终未commit不可冒终验PASS，草稿发现写PRE_REVIEW；root后续提供finalSHA再执行最终验收，11:35交本轮结果。
续用同一agy medium独立审查任务，前一PRE_REVIEW刚12:32结束，十分钟内cache复用。一级12:33改R10两处1.15，旧1df43543/1.06候选取消不终验。只读源+新OUT输出，不SSH/RPC/HTTP/key/资金/生产/git修改/后台。0真实网络，跑必要前台mock与SHA证据；旧报告/脚本严禁覆盖。不要重读全repo或重跑作者200s矩阵。目标12:40Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r10-readonly-physical-boundary；baseline389b6777c600332431aaf423c16012d22aa92255必须祖先，不硬direct父（现有1df首候选后R2新commit属同R10第二质量轮）。总对389生产diff<=20行，scope两处sharedphysical锁调用margin统一1.15，不改threshold1.05、guard529、预算142/164/82/300、calldata/费用。测试允许3源pin，finalstage依旧17pin。
原mediumPRE只3tests，没核原full181 stdout有8格一格1.049997(缺前缀的JSON拼接stdout不能漏)，所以不接受普遍'源头已修'文字。必须新的同SHA全181+8trace物理全部>=1.05/签<=5，signal后requests×1.15+response/header.age(含0.25时钟裕量)真实逐case记录，不能偷换4个phase/原3延迟，不能阈值放宽或mask audit。
root将本OUT/FINAL_READY.json写最终commit/3SHA/raw181和矩阵路径；未到仅PRE，最多前台每15秒读存在一次、最长120s，仍未到请报告缺证，不发终验ACCEPT、不自己改源。FINAL_READY到后9codepins读取真实HEAD/3sha与原stdout匹配，diff389全范围，codeclean自有report untracked列不清理。只重复需要的Readonly .1/.4/1.5和交界2tests，作者全量/8raw重新parse所有8JSON并复算数；所有模仿物理HTTP清楚synthetic，不以literal zeros当证据。
审计器rootr19量点是wrapped_urlopen完成request allowlist+budget读取后、opener.open之前的monotonic_ns，尚未DNS/socket；一级提的socket抖动确仍属限制，用统一margin解微秒差，若声明是真socket分布则有send层spy真证据，否则明确测量的是validated opener dispatch。本轮不改它/不让wrapper额外sleep掩source，不做真实request。
报告<60行，JSON字段数字由判据得，key/sign/send来源test.assert/mockspy，证据峰值memory<=300/case60s。终验写新OUT/REPORT-FINAL.md/RESULT-FINAL.json+stdout/exit，原OUT不覆盖。你自己构造的脚本只在新OUT开x，改变规格导致旧assert1.06或directparent可按最新1.15/ancestor参数机械更新，不替作者修code或绕真正失败。

OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r10-independent-agy-medium-37806734/final-1p15-cached-14ab5390
