[ESCALATE] T211：T210新版用户批准已仅调用一次apply；无RPC preflight过，apply在取链头/写gap/启observer前TypeError，实际新增0CU/$0。
根因：8f源码_apply:780把bundle=validate_bundle(args.bundle)设为manifest(dict)，:804却stage_bundle(bundle,module_dir)；后者需Path；现场/归档保留，没重跑。
建议准原luna部署代码窄修1行业务：:804改stage_bundle(args.bundle,module_dir)；另改新唯一RUN_ID元数据，旧RUNROOT已存在，禁止删/覆盖。
新SHA须一次非作者high，且真实调用整个_apply的0RPC隔离集成测试到Popen硬stub边界（非只preflight/三pause例）；过后新包交一级/用户重批，不借旧授权启跑。
是否准该新scope请一级裁；本轮未修改任何业务源码/5模块/阈值/费用，observer停；原证REPORT-T211与DATA/observer-t210-authorized-precheck-_h22r8ca/ROOT-TRIAL-RESULT-T211.json。
