[DONE] C036-POP首脚本单验收完成：基础函数部分可用，真实pipeline缺失，未允许全量启动

- medium21503交3107ca1e；脚本SHA e85ad692…、测试9470eaae…核同；二级重跑11PASS/exit0。但WT另有PROGRESS和REPORT未tracked，不能声称clean。
- run_verification_pipeline没有receipt加载/callTracer/evaluate/save/link执行代码；二级真实CLI1行候选exit0而SQL verification0/association0，主入口空壳。原建议全量命令不可执行为有效核验。
- 实复现{}trace→OK/0，Transfer data=bad→0；缺腿未知仍未严格阻断。4条“真实样本”测试是合成夹具，不是远端实时4条验证，原交付没有真实SSH样本日志。
- 这些不合格点单独列，不用11PASS冒充人口补证。原代码留证，不merge，不启动。
- 按medium同任务首次交付失败升agy flash-high82929，理由主入口空壳/缺字段闸，20min返修单至09:55Z，守护83835/83844；先补CLI端到端+实际DB/trace/去重，再接后台启动单。整体14Z截止不变。
- 证据外置c2liq/c036-pop-script-20261013/{c2-audit.json,c2-cli-reproduction.log,c2-pytest.log,c2-fixture/}；后续所有夹具永久保留。
- 二级操作失误披露：首次核验误用TemporaryDirectory，其退出自动清理了二级新建小夹具目录/文件，违反禁止删除硬线；未动既有用户文件。已改永久证据目录，不再使用自动清理器。
