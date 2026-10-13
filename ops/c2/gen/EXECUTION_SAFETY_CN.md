# gen 三级派发与验收防删流程

用户/一级新令 2026-10-13：每份新三级 spec 首段必须原文包含：

> 禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中即拒收。

1. 原位编辑 spec/任务流程，不删除重建指令。两份当前在途 spec 已补；历史已收口 spec 作为原证保留，不追改。
2. 派发前核首段原文。任务输出每次新 UUID/新路径；已有 raw/stdout/exit/manifest/fixture 不覆写、不清理。源代码与指令的已授权原位修改不以删除重建实现。
3. 验收第一步列交付脚本与实际 diff，先 rg 所禁调用，保扫描命令、stdout/exit；命中即 REJECT，不执行交付、不合入/部署。不得以清缓存、测试清理或临时目录为例外；TempDir 自动 cleanup 同禁。
4. 无命中后还需检查 alias/间接 cleanup、shell命令和覆盖已有产物行为；每次复跑用新路径/open x，不能只凭文本没命中称绝对无删除。UNKNOWN 不写0，文件未损也不能抵销禁止调用。
5. 三级在通知后验收；二级不替其运行可疑脚本。既有报告/源码保持原证，修正只新版本路径，原位维护本线资格表/任务表/交接。

建议首次调用扫描正则（仅源调用/命令，不以“NO unlink”这类说明词当已执行）：
`(^|[;&|[:space:]])rm[[:space:]]|(^|[^[:alnum:]_])unlink[[:space:]]*\(|\.unlink[[:space:]]*\(|shutil\.rmtree[[:space:]]*\(|os\.remove[[:space:]]*\(|(TemporaryDirectory|TempDir)[[:space:]]*\(`
命中必须拒收并保上下文；不能解释掉真实调用。输出覆盖安全另核 `open(...,w)` / write_text / 截断 / mkdir删除后重建链条，已有路径必须拒覆盖。
