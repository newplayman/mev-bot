[DONE] T029-R候选合入顺序与复审闸门清单已整理，仅二级统筹、不合代码、不部署

21:16Z自动催办期间自提离线统筹任务。实际git rev-parse/log/diff --name-only核对：正式int6-pre仍2bcadb23293ddf5838fee8be54d656e2a3e5be71；TTL候选516a697a直接父2bc；观察runner链为516→27352554→2112522b→752e6d34。税回归链为516→5406a97f→5b0988f4。上述源对象可读，不由对象存在推断测试或生产就绪。

| 合入项 | 实际范围/建议顺序 | 复审前提 |
|---|---|---|
| TTL/status/live时钟516 | 先由主脑批准生产税门，再作为集成起点 | 缺键/过期/非OK/future拒绝、live不使用离线注入时钟；已有T026日志 |
| 税回归5406与compat5b | 追加测试提交或另合测试分支，不重复引入516 | 比516只新增common fixture与两测试文件；不含新增生产逻辑。实际e兼容证据不代表未来live预检 |
| 观察runner752 | 在516之后合入全部三段fix链，不单摘最新752当完整feature | 相对516实际5文件（lib/runner/新consumer/新测试/sender mock事件注入）；默认关闭，fanout未覆盖；晚到事件不等全会话finality |
| 诊断摘要T028-S | 待真实候选交付后排在752之后 | 超时计数未知/残留/quiesced/scope真实日志可见；候选4f9fe87e已交，直接父752，待主脑复审 |
| T023c | 保留合入点 | 仍遵用户“暂不合”指示；只由主脑明确批准精确冻结SHA后集成，不以他线作者PASS代批准 |

税测试分支与观察分支相对516的文件集合不重叠，这是文本范围抽查，不能声称merge已执行/无语义冲突。T023c可能与runner/计划路径冲突，要在其确切批准SHA落定后由三级检查。当前未cherry-pick/merge/rebase正式分支。

候选集成后需三级执行相应受影响测试与default/live/test-mock构建、适用clippy；语义变化时按T029同机同输入legacy f1/f2口径比对（原Mac相同输入6/6一致不能冒充新候选已过，更不能冒Linux已过）。Node门由主脑排窗口，/data/共享cargo registry、nice19、P4_WINDOW及根盘/data阈值按协议；本任务没有节点授权执行或连接。

启动草案仍ready=false、binary_sha=null、Linux_gate=NOT_RUN；不得使用当前旧草案2bc二进制路径当已批准完整int6。缓存e SHA817363d0ef468637afdb851c3664a1be7f28b0bcc58aa0d813c660c139c0b538、1517entries来源已验产物；min expiry2026-10-09T16:49:59.903480Z仅绑定e冻结输入，实际启动前须再只读预检当前时间/加载对象。不修改额度余额、ACK、账本、nonce、STOP、blockfinal开关或feed配置。

重活/代码均留三级；本次仅read-only git范围抽查与复审清单。T028-S已按21:16Z裁决排退避AGY重试，后续已交4f9fe87e诊断补丁候选，见REPORT-T028-S.md；本清单未执行集成。
