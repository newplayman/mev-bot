# SMOKE新18键审查请求必填（T1J 2026-10-16T10:52Z纠偏）

请求在实际非作者ACCEPT原件提交后定稿；不得填虚构commit/PID/结论，不复用旧版本资格。

- full_stage_bindings：按当前冻结early_smoke.main自身表达式计算全部18键。
- candidate_source_manifest_entries：当前SOURCE-MANIFEST实际files条数（本轮93），不得依赖校验器默认309。
- trusted_root_file / trusted_root_sha256：冻结信任根原文件与真实SHA（本轮908a87c7…）。
- independent_committed_file：实际INDEPENDENT-COMMITTED.json路径，内含真实commit/review_path/review_sha256。
- independent_review_sha256：直接取上述真实review_sha256，并复算提交review原字节相同；不得只放嵌套对象遗漏本键。
- 材料文件：gas/asset/deployment/cross原字节与18键；candidate根、closure、完整SOURCE清单；原测试stdout/stderr/exit与独审真实dispatch/UUID/输出溯源。

一级level1返回后，除了书面ACCEPT/验证器输出，生产Qualification还要该角色机器可读review.json（18键/独立UUID/真实进程身份）、dispatch/output及真实commit溯源；若缺则报一级补角色原件，不从测试PID或其他角色借身份、不伪造一级review。

修正请求只写新文件，原已审请求保留。资格装配在冻结ProductionQualification上离线验证，未齐仍BLOCKED；生产追加/readonly/key仅stat/最终终审顺序依用户原文与一级专项条件，C2不向t2下执行指令。

## T496 装配依赖补项（2026-10-16T14:40Z裁）
readonly包必须携cross-sender source_files每份原件并逐项核存在/SHA；本轮create-closeout-archive.json=bc60e8e4为必备输入。只读校验器 `ops/c2/liq/bin/check-readonly-input-dependencies.py`；完整清单见SMOKE-READONLY-INPUTS-ASSEMBLY-CHECKLIST.md。不得把源清单有声明等同文件已部署。
