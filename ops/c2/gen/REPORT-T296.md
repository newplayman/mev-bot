[DONE] T296 两轮t2独审部分收口；一级已裁A、原sonnet作者fix4负责

- T293 PID89986实823.816s已退，REVIEW/RESULT/两driver/23局部tests/多阶段JSON齐；本轮不再第三派同范围B独审。原三安全阈值未据此放宽，生产不动。
- root核trace导入顺序原t2 research插到最前，可能混入旧gen_loop/opportunity_generator；root新路径显式固定research namespace与模块来源后，真实finalize_carrier_with_quote→build_templates→template_to_candidate→closed_state_candidate_issues/check_scheme_a_candidate实过调用。原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t296-root-contract-s9dy_va0，模块__file__逐项在stdout。
- 确认负例：原carrier直接被schema_version拒；仅加schema_version后被block/log identity拒；加block/block_hash后被source审计拒。源自实际冻结helper，明确synthetic prequote+quote fixture；没有执行真实trigger replay/仓位读/完整发送路径，因此不能叫fullpath。root未补任何PASS证明，仅复现拒因。
- S0实际candidate遭closed_state字段检查10项拒绝；六组静态字段差异中前三个是实际逐步拒，后续price/registry包装的报错部分为脚本文字，不能称全部6条都实际测过。source_family=local_research是synthetic输入，不能推广为真实路由总是local_research。
- 原四artifact摘要漏末尾newline，不采为文件SHA；root新ROOT-ARTIFACT-SHAS.json按实字节重算。原TEST-DRIVER定义guarded_open未安装、real_keys/signature计数初值而未量测，故不接受它的完整0秘密/签名动态证明；23指定测试exit0原输出保留，仅局部功能。roottrace全程外层audit拒socket/process/delete/secret/包外写，0RPC/paid/生产。
- 结论是待整合/拒完整发布，非“sender资金阈值安全已全验”。建议A：gen提供完整真实证据封装，冻结t2严格consumer不变；不足即UNKNOWN，不做字段别名后伪填PASS。备选B：t2接平坦形状但保持同等全部原证字段，须t2本人授权码与新SHA。具体待裁<=5行见SCHEME-A-CONTRACT-RULING-T296-CN.md；候选实现草案已备，不自行改码。
- T295现已结束(379s/exit0/回执兼容)，正核四样本纠正与24call提案，不等裁空等。

最新一级裁决：A已批准，gen侧真实证据bridge仅三业务+三测试，不改t2/sender/continuous，原sonnet作者同分支fix4/75min；本线已登记且不另派。当前仍未拿到fix4 SHA，不宣称兼容已修或生产就绪。
